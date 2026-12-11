import os

from dotenv import load_dotenv
from pymongo import MongoClient

load_dotenv()

MONGO_URI = os.environ.get(
    "MONGO_URI",
    "mongodb://localhost:27017/"
)

client = MongoClient(
    MONGO_URI,
    serverSelectionTimeoutMS=5000,
    tz_aware=True,
    connect=False
)

db = client[
    os.environ.get(
        "MONGO_DB",
        "ganado_inteligente"
    )
]

vacas = db["vacas"]
collares = db["collares"]
mediciones = db["mediciones"]
pesajes = db["pesajes"]
alertas = db["alertas"]