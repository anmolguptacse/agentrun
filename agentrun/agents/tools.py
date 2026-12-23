"""Tool definitions shown to the model. Each maps 1:1 to a CodeFixEnv action.

`strict: True` makes the API guarantee the arguments match the schema
(requires additionalProperties: false and every property listed in required).
"""

TOOLS = [
    {
        "name": "run_shell",
        "description": (
            "Run a bash command in the repository root and return exit code, stdout and stderr. "
            "Use it to explore files, run tests, or inspect output. No network access. "
            "Commands time out after 60 seconds."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"command": {"type": "string", "description": "The bash command."}},
            "required": ["command"],
            "additionalProperties": False,
        },
    },
    {
        "name": "read_file",
        "description": "Read a text file. Path is relative to the repository root.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "write_file",
        "description": (
            "Create or overwrite a file with the given full content. "
            "Path is relative to the repository root."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"],
            "additionalProperties": False,
        },
    },
    {
        "name": "submit",
        "description": (
            "Finish the task. Call this once you have fixed the code and the tests pass. "
            "The repository is graded right after; no further actions are possible."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        },
    },
]

SYSTEM_PROMPT = """You are a software engineer fixing a bug in a small Python repository.
Work inside the repository using the tools. Read the relevant code and tests, find the
root cause, fix the source code (never edit the tests), run the tests to confirm, then
call `submit`. Keep tool outputs short: prefer targeted commands over dumping large files."""
