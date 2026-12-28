
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(
    title="BD Task Hub API",
    description="Telegram Earning Mini App Backend",
    version="1.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/")
def home():
    return {
        "status": "success",
        "message": "Welcome to BD Task Hub API",
        "app": "BD Task Hub",
        "version": "1.0.0"
    }

@app.get("/health")
def health():
    return {
        "status": "healthy",
        "service": "BD Task Hub Backend"
    }

@app.get("/api/info")
def info():
    return {
        "name": "BD Task Hub",
        "platform": "Telegram Mini App",
        "backend": "FastAPI",
        "version": "1.0.0"
    }
