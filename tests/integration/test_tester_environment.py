"""测试会话环境开关：平台、模块启用状态与权限。"""

from core.tester import All, Contains, ContainsAll, Not, Tester, func_case


@func_case
async def test_default_environment(tester: Tester):
    """默认环境保留全部模块与超级用户身份"""
    await tester.integrate("~coin", Contains("硬币"), "默认无需启用模块即可执行命令")
    await tester.integrate(
        "~wiki-audit query https://example.test/wiki/Page",
        Not(Contains("你没有使用该命令的权限")),
        "默认发送者为超级用户",
    )
    return tester


@func_case
async def test_environment_platform(tester: Tester):
    """platform 指定会话平台并切换可用模块集合"""
    await tester.integrate(
        "~whoami",
        ContainsAll("QQ|0", "QQ|Group|0"),
        "会话 ID 应跟随指定平台",
        platform="QQ|Group",
    )
    return tester


@func_case
async def test_environment_require_enable(tester: Tester):
    """require_enable 按场景真实启用状态判定"""
    await tester.integrate(
        ["~coin", "是"],
        All(Contains("未开启"), Contains("硬币")),
        "未启用模块应先提示开启，确认后再执行命令",
        require_enable=True,
    )
    await tester.integrate("~coin", Contains("硬币"), "开启后可直接执行命令", require_enable=True)
    return tester


@func_case
async def test_environment_superuser(tester: Tester):
    """superuser=False 时受限命令被拒绝"""
    await tester.integrate(
        "~wiki-audit query https://example.test/wiki/Page",
        Contains("你没有使用该命令的权限"),
        "非超级用户不可使用受限模块",
        superuser=False,
    )
    return tester


@func_case
async def test_environment_admin(tester: Tester):
    """admin=False 时管理员命令被拒绝"""
    await tester.integrate(
        "~admin list",
        Contains("仅能被"),
        "非管理员不可使用管理员命令",
        superuser=False,
        admin=False,
    )
    await tester.integrate(
        "~admin list",
        Contains("管理员"),
        "超级用户仍可执行管理员命令",
        admin=False,
    )
    return tester
