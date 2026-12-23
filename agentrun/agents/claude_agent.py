"""A Claude agent driven by a manual tool-use loop.

    observation = env.reset()
    loop:  model -> tool_use blocks -> env.step() each -> tool_result -> model ...
    until: the agent calls submit, stops on its own, or hits max_steps
    then:  reward = env.final_reward()

We own the loop (instead of a hosted agent) because the loop IS the product
here: we need per-step traces, step/token limits, cost accounting, and
environment-defined tools that run in our sandbox.
"""

import logging
import time
from dataclasses import dataclass, field
from typing import Any

import anthropic

from agentrun.agents.pricing import cost_usd
from agentrun.agents.tools import SYSTEM_PROMPT, TOOLS
from agentrun.envs.base import Action, Env
from agentrun.errors import NonRetryableError
from agentrun.worker.executor import ExecutionResult, StepRecord

log = logging.getLogger("agentrun.agent")


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def add(self, u: Any) -> None:
        self.input_tokens += getattr(u, "input_tokens", 0) or 0
        self.output_tokens += getattr(u, "output_tokens", 0) or 0
        self.cache_read_tokens += getattr(u, "cache_read_input_tokens", 0) or 0
        self.cache_write_tokens += getattr(u, "cache_creation_input_tokens", 0) or 0

    @property
    def total_input(self) -> int:
        return self.input_tokens + self.cache_read_tokens + self.cache_write_tokens


@dataclass
class AgentConfig:
    max_steps: int = 30  # model turns per episode
    max_tokens: int = 16000  # per model response
    effort: str | None = None  # e.g. "low" to save tokens; None = model default


@dataclass
class EpisodeResult:
    reward: float
    steps: list[StepRecord] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    stop: str = ""  # why the episode ended: submitted | agent_stopped | max_steps | <stop_reason>


class ClaudeAgent:
    def __init__(self, client: Any, model: str, config: AgentConfig | None = None):
        self.client = client  # anthropic.AsyncAnthropic (or a fake with the same shape in tests)
        self.model = model
        self.config = config or AgentConfig()

    async def _call_model(self, messages: list[dict]) -> Any:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.config.max_tokens,
            "system": SYSTEM_PROMPT,
            "tools": TOOLS,
            "messages": messages,
            # Every turn resends the whole history; caching makes the repeated
            # prefix ~10x cheaper on all turns after the first.
            "cache_control": {"type": "ephemeral"},
        }
        if self.config.effort:
            kwargs["output_config"] = {"effort": self.config.effort}
        try:
            return await self.client.messages.create(**kwargs)
        except (
            anthropic.AuthenticationError,
            anthropic.PermissionDeniedError,
            anthropic.NotFoundError,
            anthropic.BadRequestError,
        ) as e:
            # Retrying won't fix a bad key, unknown model or invalid request.
            raise NonRetryableError(f"{type(e).__name__}: {e}") from e
        except TypeError as e:
            # The SDK raises TypeError (not an API error) when NO credentials are configured.
            if "authentication" in str(e).lower():
                raise NonRetryableError(f"no Claude API credentials: {e}") from e
            raise
        # RateLimitError / APIConnectionError / 5xx propagate (the SDK already retried
        # them); the worker then retries the whole run with backoff.

    async def run_episode(self, env: Env) -> EpisodeResult:
        result = EpisodeResult(reward=0.0)
        messages: list[dict] = [{"role": "user", "content": await env.reset()}]
        done = False

        for _turn in range(self.config.max_steps):
            response = await self._call_model(messages)
            result.usage.add(response.usage)
            stop = response.stop_reason

            if stop == "schema_enforcement_failed":
                continue  # discard this response, run none of its calls, ask again
            messages.append({"role": "assistant", "content": response.content})
            if stop == "end_turn":
                result.stop = "agent_stopped"  # stopped without submit; graded below
                break
            if stop != "tool_use":
                result.stop = stop  # max_tokens, refusal, ...: don't run partial calls
                break

            note = " ".join(b.text for b in response.content if b.type == "text").strip()
            tool_results = []
            for block in (b for b in response.content if b.type == "tool_use"):
                t0 = time.monotonic()
                sr = await env.step(Action(block.name, dict(block.input)))
                action = {"tool": block.name, **dict(block.input)}
                if note:
                    action["note"], note = note[:500], ""
                result.steps.append(
                    StepRecord(action, sr.observation, int((time.monotonic() - t0) * 1000))
                )
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": sr.observation,
                        "is_error": sr.is_error,
                    }
                )
                if sr.done:
                    done = True
                    break
            if done:
                result.stop = "submitted"
                break
            # All results go back in ONE user message (keeps parallel tool use working).
            messages.append({"role": "user", "content": tool_results})
        else:
            result.stop = "max_steps"

        result.reward = await env.final_reward()  # graded even if the agent never submitted
        log.info(
            "episode done: stop=%s reward=%.1f steps=%d tokens_in=%d tokens_out=%d",
            result.stop, result.reward, len(result.steps),
            result.usage.total_input, result.usage.output_tokens,
        )  # fmt: skip
        return result

    def to_execution_result(self, ep: EpisodeResult) -> ExecutionResult:
        u = ep.usage
        steps = list(ep.steps)
        steps.append(StepRecord({"tool": "_episode_end", "stop": ep.stop}, f"reward={ep.reward}"))
        return ExecutionResult(
            reward=ep.reward,
            steps=steps,
            tokens_in=u.total_input,
            tokens_out=u.output_tokens,
            cost_usd=cost_usd(
                self.model,
                u.input_tokens,
                u.output_tokens,
                u.cache_read_tokens,
                u.cache_write_tokens,
            ),
        )
