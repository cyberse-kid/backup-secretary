from pymongo import MongoClient
import os
from dotenv import load_dotenv

load_dotenv()

try:
    client = MongoClient(os.getenv("MONGO_URI"))
    # El comando 'ping' verifica si el servidor responde
    client.admin.command('ping')
    print("✅ ¡Conexión exitosa a MongoDB!")
except Exception as e:
    print(f"❌ Error: {e}")