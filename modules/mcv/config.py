from core.builtins.config.decorator import on_module_config


@on_module_config("mcv", secret=True)
class MCVSecretConfig:
    gdk_refresh_token: str = ""
