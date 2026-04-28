from logging.handlers import RotatingFileHandler
from datetime import datetime
import os
import logging
import asyncio
import re
from app.utils.websocket_manager import active_connections  # Import here

class WebSocketLogHandler(logging.Handler):
    """Custom log handler that streams logs to connected WebSocket clients."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.message_buffer = []
        self.is_broadcasting = False

    def emit(self, record):
        raw_log = self.format(record)
        log_entry = raw_log.strip()
        log_entry = re.sub(r"\x1B\[[0-9;]*[a-zA-Z]", "", log_entry)
        debug_logger = logging.getLogger("debug_logger")
        debug_logger.debug(f"Raw log: {raw_log}, Filtered log: {log_entry}")
        if not log_entry:
            debug_logger.debug("Log filtered out (empty after processing)")
            return
        debug_logger.debug(f"Log: {log_entry}, connections: {len(active_connections) if active_connections else 0}, buffer_size: {len(self.message_buffer)}")
        if not self.is_broadcasting:
            try:
                self.is_broadcasting = True
                loop = asyncio.get_event_loop()
                if loop.is_running() and active_connections and len(active_connections) > 0:
                    debug_logger.debug(f"Broadcasting log: {log_entry}")
                    asyncio.create_task(broadcast_message(log_entry))
                    self.message_buffer = []
                else:
                    debug_logger.debug(f"Buffering log: {log_entry}")
                    self.message_buffer.append(log_entry)
            except Exception as e:
                debug_logger.error(f"Failed to broadcast log: {e}")
                self.message_buffer.append(log_entry)
            finally:
                self.is_broadcasting = False

    async def flush_buffer(self):
        debug_logger = logging.getLogger("debug_logger")
        debug_logger.debug(f"Flushing buffer, size: {len(self.message_buffer)}")
        if active_connections and len(active_connections) > 0:
            for message in self.message_buffer[:]:
                debug_logger.debug(f"Flushing log: {message}")
                await broadcast_message(message)
            self.message_buffer = []

class TestLogger:
    session_log = None

    def __init__(self, log_dir="app/logs", max_bytes=1048576, backup_count=5):
        self.log_dir = log_dir
        os.makedirs(self.log_dir, exist_ok=True)

        date_str = datetime.now().strftime("%Y-%m-%d")
        self.event_log_file = f"{self.log_dir}/app_events_{date_str}.log"

        self.event_logger = logging.getLogger("lte_test_app")
        self.event_logger.setLevel(logging.DEBUG)

        self.debug_logger = logging.getLogger("debug_logger")
        self.debug_logger.setLevel(logging.DEBUG)
        debug_handler = RotatingFileHandler(
            f"{self.log_dir}/debug.log", maxBytes=max_bytes, backupCount=backup_count
        )
        debug_handler.setFormatter(logging.Formatter("%(asctime)s [%(name)s] %(levelname)s: %(message)s"))
        if not self.debug_logger.handlers:
            self.debug_logger.addHandler(debug_handler)

        event_handler = RotatingFileHandler(
            self.event_log_file, maxBytes=max_bytes, backupCount=backup_count
        )
        event_formatter = logging.Formatter(
            "%(asctime)s [%(name)s] %(levelname)s: %(message)s"
        )
        event_handler.setFormatter(event_formatter)

        ws_handler = WebSocketLogHandler()
        ws_handler.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))

        if not self.event_logger.handlers:
            self.event_logger.addHandler(event_handler)
            self.event_logger.addHandler(ws_handler)

    def log(self, message: str, level: str = "info"):
        log_fn = getattr(self.event_logger, level, self.event_logger.info)
        log_fn(message)

    def info(self, message: str): self.log(message, "info")
    def debug(self, message: str): self.log(message, "debug")
    def warning(self, message: str): self.log(message, "warning")
    def error(self, message: str): self.log(message, "error")

    def get_session_log_file(self, session_id: str) -> str:
        os.makedirs(self.log_dir, exist_ok=True)
        self.session_log = f"{self.log_dir}/session_log_{session_id}.log"
        return self.session_log

    def log_test_result(self, test_type: str, info: str = "No info provided"):
        test_type = test_type.lower().replace(" ", "_")
        timestamp = datetime.now().isoformat()
        log_line = f"{timestamp} - [{test_type.upper()}] - Info: {info}\n"
        log_file = self.session_log if self.session_log else self.event_log_file
        try:
            with open(log_file, "a") as f:
                f.write(log_line)
        except Exception as e:
            self.event_logger.error(f"Failed to write to log file {log_file}: {e}")
            with open(self.event_log_file, "a") as f:
                f.write(log_line)

    async def flush_buffer(self):
        """Flush buffered logs from WebSocketLogHandler."""
        ws_handler = next((h for h in self.event_logger.handlers if isinstance(h, WebSocketLogHandler)), None)
        if ws_handler:
            await ws_handler.flush_buffer()

logger = TestLogger()