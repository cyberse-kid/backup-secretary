# core/mongo.py
from pymongo import MongoClient, ASCENDING, DESCENDING
from django.conf import settings

_client = None

def get_db():
    global _client
    if _client is None:
        _client = MongoClient(settings.MONGO_URI)
    return _client[settings.MONGO_DB_NAME]

def col(name: str):
    return get_db()[name]