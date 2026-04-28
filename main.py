from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, WebSocket
from fastapi.websockets import WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
import os
from alembic import command
from alembic.config import Config
from app.modules.database import DatabaseManager
from app.routes.testAPI import router as test_api_router
from app.utils.websocket_manager import connect, disconnect, active_connections
from app.utils.logger import logger
from app.utils.config_loader import CONFIG_FILE, device_id

active_connections.clear()  # Reset connections on startup


# --------- Alembic migrations ---------
def run_migrations():
    """Run Alembic migrations automatically on startup."""
    alembic_cfg = Config(os.path.join(os.path.dirname(__file__), "alembic.ini"))
    alembic_cfg.set_main_option("script_location", "alembic")
    command.upgrade(alembic_cfg, "head")

# --------- Lifespan management ---------
@asynccontextmanager
async def lifespan(app: FastAPI):
    db_manager = DatabaseManager(device_id)
    db_manager.initialize()
    print("✅ App startup complete, DB initialized")
    try:
        yield
    finally:
        # 🛑 Shutdown
        print("🛑 Shutting down gracefully...")
        db_manager.close()
        # If you have WebSocket cleanup, background threads, GPIO cleanup, etc.
        # do it here.
        print("✅ Cleanup done")

# --------- App Setup ---------
app = FastAPI(
    title="LTE Test Web Server",
    description="FastAPI server for LTE module testing on Raspberry Pi, with GPS mapping.",
    version="1.0.0",
    lifespan=lifespan
)

# Store LTE module initialization result in app state
app.state.lte_initialized = True
app.state.device_id = device_id

# Mount static files + templates
app.mount("/static", StaticFiles(directory="app/static"), name="static")
templates = Jinja2Templates(directory="app/templates")

# Include routers
app.include_router(test_api_router, prefix="/api")

# --------- Routes ---------
@app.get("/")
async def root(request: Request):
    from app.utils.config_loader import load_config_file
    config = load_config_file(device_id, CONFIG_FILE)
    return templates.TemplateResponse("index.html", {"request": request, "config": config})

@app.websocket("/ws/logs")
async def websocket_endpoint(websocket: WebSocket):
    await connect(websocket)  # Use connect to accept and add connection
    try:
        while True:
            await websocket.receive_text()  # Keep connection alive
    except WebSocketDisconnect:
        await disconnect(websocket)  # Safely remove client
    except Exception as e:
        logger.error(f"WebSocket error: {e}")
        await disconnect(websocket)


@app.get("/v2")
async def v2(request: Request):
    return templates.TemplateResponse("index v2.html", {"request": request})

@app.get("/v3")
async def v3(request: Request):
    return templates.TemplateResponse("index v3.html", {"request": request})

if __name__ == "__main__":
    run_migrations()
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8080, reload=False, timeout_keep_alive=5)