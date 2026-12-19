import orjson
from PIL import Image as PILImage

from core.constants.path import cache_path
from core.logger import Logger
from core.utils.http import get_url, download


async def uuid_to_name(uuid):
    res = orjson.loads(await get_url(f"https://api.mojang.com/user/profile/{uuid}", 200))
    return res.get("name")


async def name_to_uuid(name):
    res = orjson.loads(await get_url(f"https://api.mojang.com/users/profiles/minecraft/{name}", 200))
    return res.get("id")


async def uuid_to_skin_and_cape(uuid):
    try:
        render = await download(f"https://crafatar.com/renders/body/{uuid}?overlay")
        skin = await download(f"https://crafatar.com/skins/{uuid}")
        is_cape = True
        try:
            await get_url(f"https://crafatar.com/capes/{uuid}", 200, logging_err_resp=False)
        except ValueError:
            is_cape = False
        path = None
        if is_cape and (cape_download := await download(f"https://crafatar.com/capes/{uuid}")) is not None:
            cape = PILImage.open(cape_download)
            cape.crop((0, 0, 10, 16))
            path = cache_path / f"{uuid}_fixed.png"
            cape.save(path)
        return {"render": render, "skin": skin, "cape": path}
    except Exception:
        Logger.warning("Unable to render player module, skip.")
        return None


__all__ = ["uuid_to_name", "name_to_uuid", "uuid_to_skin_and_cape"]
