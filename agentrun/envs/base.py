"""Gym-style environment interface for agent tasks.

    obs = await env.reset()                 # task description
    while not done:
        result = await env.step(action)     # observation, reward, done
    reward = await env.final_reward()       # graded outcome of the episode
    await env.close()

This is the same shape RL libraries use (reset/step), so the same environments
can feed both evaluation (score a model) and training (reward signal).
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Action:
    tool: str
    args: dict[str, Any] = field(default_factory=dict)


@dataclass
class StepResult:
    observation: str
    reward: float = 0.0
    done: bool = False
    is_error: bool = False  # the action failed (bad path, unknown tool...) - shown to the agent
    info: dict[str, Any] = field(default_factory=dict)


class Env(ABC):
    @abstractmethod
    async def reset(self) -> str:
        """Start a fresh episode; return the initial observation (the task prompt)."""

    @abstractmethod
    async def step(self, action: Action) -> StepResult:
        """Apply one action and return what happened."""

    @abstractmethod
    async def final_reward(self) -> float:
        """Grade the episode (also when the agent never submitted)."""

    @abstractmethod
    async def close(self) -> None:
        """Release resources (destroy the sandbox). Safe to call twice."""
