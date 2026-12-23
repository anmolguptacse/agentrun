class NonRetryableError(Exception):
    """A failure that retrying cannot fix (bad API key, invalid request, unknown model).

    The worker marks the run FAILED immediately instead of burning retries.
    Any other exception is treated as a transient infrastructure error and retried.
    """
