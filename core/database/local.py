import hashlib
import time

from tortoise import fields

from core.constants.path import database_path
from .base import DBModel

database_path.mkdir(parents=True, exist_ok=True)

DB_LINK = "sqlite://database/local.db"


class DirtyWordCache(DBModel):
    hash_id = fields.CharField(max_length=64, primary_key=True)
    desc = fields.TextField()
    result = fields.JSONField(default=dict)
    timestamp = fields.DatetimeField(auto_now=True)

    class Meta(DBModel.Meta):
        abstract = False
        table = "dirty_word_cache"

    @staticmethod
    def make_hash(text: str, namespace: str = "") -> str:
        cache_key = f"{namespace}\0{text}" if namespace else text
        return hashlib.sha256(cache_key.encode("utf-8")).hexdigest()

    @classmethod
    async def check(cls, query_word, namespace: str = ""):
        hash_id = cls.make_hash(query_word, namespace)
        query = await cls.filter(hash_id=hash_id).first()

        if query and time.time() - query.timestamp.timestamp() > 86400:
            await query.delete()
            return None

        return query


class CrowdinActivityRecords(DBModel):
    hash_id = fields.CharField(max_length=512, primary_key=True)

    class Meta(DBModel.Meta):
        abstract = False
        table = "crowdin_activity_records"

    @classmethod
    async def check(cls, txt: str):
        query_hash = hashlib.sha256(txt.encode(encoding="UTF-8")).hexdigest()

        query = await cls.filter(hash_id=query_hash).first()
        if not query:
            query = await cls.create(hash_id=query_hash)
            await query.save()
            return False
        return True
