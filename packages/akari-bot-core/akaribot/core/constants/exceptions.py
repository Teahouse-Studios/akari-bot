class SendMessageFailed(BaseException):
    pass


class SessionFinished(BaseException):
    pass


class WaitCancelException(BaseException):
    pass


class AbuseWarning(Exception):
    pass


class ConfigFileNotFound(Exception):
    pass


class ConfigOperationError(Exception):
    pass


class ConfigValueError(Exception):
    pass


class ConfigNotInitializedError(Exception):
    pass


class ExternalException(Exception):
    pass


class OptionalDependencyMissing(ImportError):
    """可选依赖组（extra）未安装，异常消息应包含安装指引。

    继承 ``ImportError``，使既有的 ``except ImportError`` 回退逻辑（例如公开接口模块的按需导入）继续生效。
    """


class InvalidCommandFormatError(Exception):
    pass


class InvalidHelpDocTypeError(Exception):
    pass


class SessionContextUnavailable(ValueError):
    pass


class InvalidTemplatePattern(Exception):
    pass


class NoReportException(Exception):
    pass


class QueueAlreadyRunning(Exception):
    pass


class TestException(Exception):
    pass
