# core/mongo.py
from pymongo import MongoClient, ASCENDING, DESCENDING
from django.conf import settings

_client = None


def get_db():
    global _client
    if _client is None:
        if not settings.MONGO_URI:
            raise RuntimeError(
                'MONGO_URI no está configurada. Revisa las Application Settings '
                'de Azure y el archivo .env local.'
            )
        _client = MongoClient(
            settings.MONGO_URI,
            serverSelectionTimeoutMS=getattr(
                settings, 'MONGO_SERVER_SELECTION_TIMEOUT_MS', 5000
            ),
            connectTimeoutMS=getattr(
                settings, 'MONGO_CONNECT_TIMEOUT_MS', 5000
            ),
            socketTimeoutMS=getattr(
                settings, 'MONGO_SOCKET_TIMEOUT_MS', 20000
            ),
            maxPoolSize=getattr(settings, 'MONGO_MAX_POOL_SIZE', 20),
        )
    return _client[settings.MONGO_DB_NAME]


def col(name: str):
    return get_db()[name]
