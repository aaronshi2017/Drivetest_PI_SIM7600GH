# test_lte_serial.py
import json
from app.modules.lte_module import LTEModule
from app.utils.logger_bak_3 import logger

# Sample config (replace with your actual config or load from file)
config = {
    "LTE_B2_AT_Command": "AT+CNBP=0x40000000,0x0000000000000000000000000000000000000000000000000000000000000002,0x000000000000003F",
    "LTE_AllBand_AT_Command": "AT+CNBP=0x100200000EE80380,0x480000000000000000000000000000000000000000000042000007FFFFDF3FFF,0x000000000000003F",
    "PING_DESTINATION": "8.8.8.8",
    "apn": "ltemobile.apn",
    "rf_times": 3,
    "sms_times": 5,
    "ping_times": 4,
    "device_id": "test_device",
    "plmn": "302720"
}

def test_serial_init():
    logger.info("Starting test for serial port initialization...")
    lte = LTEModule(config)
    
    if lte.ser and lte.ser.is_open:
        logger.info(f"Serial port initialized successfully: {lte.ser.port}")
        print(f"Serial port: {lte.ser.port}")
        lte.ser.close()
    else:
        logger.error("Failed to initialize serial port")
        print("Test failed: Serial port not initialized")
        raise Exception("Serial initialization failed")

if __name__ == "__main__":
    test_serial_init()