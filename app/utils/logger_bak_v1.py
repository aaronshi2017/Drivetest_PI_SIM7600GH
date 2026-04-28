# app/utils/logger.py
import logging
from logging.handlers import RotatingFileHandler
from app.utils.websocket_manager import broadcast_message
from datetime import datetime
import os
import asyncio


class WebSocketLogHandler(logging.Handler):
    """Custom log handler that streams logs to connected WebSocket clients."""

    def emit(self, record):
        log_entry = self.format(record)
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                asyncio.create_task(broadcast_message(log_entry))
        except RuntimeError:
            # No running loop (e.g., during startup)
            pass


class TestLogger:
    """
    Logger for capturing test results. Logs to:
      - Per-session files
      - App-wide event log
      - WebSocket broadcast
    """
    session_log = None

    def __init__(self, log_dir="app/logs", max_bytes=1048576, backup_count=5):
        self.log_dir = log_dir
        os.makedirs(self.log_dir, exist_ok=True)

        # Event log file (rotates daily size-based)
        date_str = datetime.now().strftime("%Y-%m-%d")
        self.event_log_file = f"{self.log_dir}/app_events_{date_str}.log"

        # Base logger
        self.event_logger = logging.getLogger("lte_test_app")
        self.event_logger.setLevel(logging.DEBUG)

        # File handler
        event_handler = RotatingFileHandler(
            self.event_log_file, maxBytes=max_bytes, backupCount=backup_count
        )
        event_formatter = logging.Formatter(
            "%(asctime)s [%(name)s] %(levelname)s: %(message)s"
        )
        event_handler.setFormatter(event_formatter)

        # WebSocket handler
        ws_handler = WebSocketLogHandler()
        ws_handler.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))

        # Prevent duplicate handlers
        if not self.event_logger.handlers:
            self.event_logger.addHandler(event_handler)
            self.event_logger.addHandler(ws_handler)

    # Core logging
    def log(self, message: str, level: str = "info"):
        log_fn = getattr(self.event_logger, level, self.event_logger.info)
        log_fn(message)

    # Shortcuts
    def info(self, message: str): self.log(message, "info")
    def debug(self, message: str): self.log(message, "debug")
    def warning(self, message: str): self.log(message, "warning")
    def error(self, message: str): self.log(message, "error")

    # Session log file
    def get_session_log_file(self, session_id: str) -> str:
        os.makedirs(self.log_dir, exist_ok=True)
        self.session_log = f"{self.log_dir}/session_log_{session_id}.log"
        return self.session_log

    def log_test_result(self, test_type: str, info: str = None):
        """Write human-readable test results into session-specific or event log."""
        timestamp = datetime.now().isoformat()
        log_line = f"{timestamp} - [{test_type.upper()}] - Info: {info}\n"

        log_file = self.session_log if self.session_log else self.event_log_file

        try:
            with open(log_file, "a") as f:
                f.write(log_line)
        except Exception as e:
            self.event_logger.error(f"Failed to write to log file {log_file}: {e}")
            # Fallback to event log
            with open(self.event_log_file, "a") as f:
                f.write(log_line)


# Global logger instance
logger = TestLogger()
