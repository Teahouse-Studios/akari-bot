"""通用核心配置模板。"""

from akaribot.core.builtins.config.decorator import on_config
from akaribot.core.constants.default import (
    base_superuser_default,
    bug_report_url_default,
    command_prefix_default,
    confirm_command_default,
    db_path_default,
    donate_url_default,
    help_url_default,
    help_page_url_default,
    ignored_sender_default,
    issue_url_default,
    locale_url_default,
    qq_test_group_url_default,
    regex_disable_prefix_default,
    repo_url_default,
)


@on_config("config")
class CoreConfig:
    """核心配置模板。"""

    debug: bool = False
    timezone_offset: str = "+8"
    allow_request_private_ip: bool = False
    private_ip_allowlist: list = []
    schedule_interval_multiplier: float = 1.0
    use_emote: bool = False
    use_font_mirror: bool = False
    use_secrets_random: bool = False
    ffmpeg_path: str = ""
    media_compression_threshold: float = 10
    proxy_disable_ssl: bool = False
    shared_adapter_host: bool = False
    isolated_adapters: list = ["telegram"]

    base_superuser: list = base_superuser_default
    ignored_sender: list = ignored_sender_default
    report_targets: list = []
    retired_clients: list = []

    command_prefix: list = command_prefix_default
    regex_disable_prefix: list = regex_disable_prefix_default
    confirm_command: list = confirm_command_default
    mention_required: bool = False
    no_confirm: bool = False
    quick_confirm: bool = True

    enable_analytics: bool = True
    enable_bind_auto: bool = False
    enable_commit_url: bool = True
    enable_dirty_check: bool = False
    check_use_textscan_v1: bool = False
    enable_urlmanager: bool = False
    auto_purge_crontab: str = "0 0 * * *"

    typo_check_module_score: float = 0.6
    typo_check_command_score: float = 0.3
    typo_check_args_score: float = 0.5
    typo_check_options_score: float = 0.3
    typo_check_module_diff_ratio: float = 0.5
    typo_check_args_diff_ratio: float = 0.5

    enable_tos: bool = True
    tos_warning_counts: int = 5
    tos_temp_ban_time: int = 300

    enable_petal: bool = False
    enable_get_petal: bool = False
    petal_gained_limit: int = 0
    petal_lost_limit: int = 0
    petal_sign_min: int = 2
    petal_sign_max: int = 12
    petal_sign_distribution: str = "uniform"
    petal_sign_rate: float = 0.5
    petal_reset_crontab: str = "0 0 1 * *"
    petal_keep_rate: float = 0.1

    enable_joke: bool = True
    shuffle_rate: float = 0.1
    enable_rickroll: bool = True
    rickroll_msg: str = "https://b23.tv/vXaKjqJ"

    bug_report_url: str = bug_report_url_default
    donate_url: str = donate_url_default
    help_url: str = help_url_default
    help_page_url: str = help_page_url_default
    issue_url: str = issue_url_default
    locale_url: str = locale_url_default
    qq_test_group_url: str = qq_test_group_url_default
    repo_url: str = repo_url_default


# 密钥项保存在 `config.toml` 的 `[secret]` 配置表中，因此配置表名为 `config` 并通过 `secret` 标志区分。
# 禁止声明为 `on_config("secret")`，否则会查找不存在的 `secret.toml`。
@on_config("config", secret=True)
class CoreSecretConfig:
    """核心机密配置模板。"""

    db_path: str = db_path_default
    proxy: str = ""
    check_access_key_id: str = ""
    check_access_key_secret: str = ""
    ff3_key: str = ""
    ff3_tweak: str = ""
