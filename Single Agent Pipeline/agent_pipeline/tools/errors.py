class ToolError(Exception):
    """Expected, model-recoverable tool failure; its message is returned to the model."""
