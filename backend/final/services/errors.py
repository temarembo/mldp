class ItemNotFoundError(Exception):
    pass


class ItemClosedError(Exception):
    pass


class ModelError(Exception):
    pass


class ModelTimeoutError(Exception):
    pass


class DatabaseUnavailableError(Exception):
    pass


class ConcurrentUpdateError(Exception):
    pass


class ModelRejectedError(Exception):
    pass
