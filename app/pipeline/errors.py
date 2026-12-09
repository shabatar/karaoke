class PipelineError(Exception):
    """User-facing failure. `key` maps to an i18n message `err_<key>`."""

    def __init__(self, key: str, **params):
        super().__init__(key)
        self.key = key
        self.params = params


class Cancelled(Exception):
    pass
