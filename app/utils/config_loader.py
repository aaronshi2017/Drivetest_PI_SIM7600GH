# app/utils/config_loader.py
import os, json
import subprocess
from app.utils.logger_bak_3 import logger

CONFIG_PATH = 'app/data'
CONFIG_FILE = os.path.join(CONFIG_PATH, 'config.json')

# Global flag to control test loops
session_test_loops = {}  # Dictionary to track test loops per session

def get_device_id():
    """Generate a device ID from the Raspberry Pi's MAC address."""
    try:
        output = subprocess.check_output("ip link show end0", shell=True).decode()
        for line in output.splitlines():
            if "link/ether" in line:
                mac = line.split()[1].replace(":", "")
                logger.info(f"Generated device_id from MAC: {mac}")
                return mac
        logger.error("Failed to get MAC from end0, using default")
        return "00000000"
    except Exception as e:
        logger.error(f"Failed to get device ID: {str(e)}")
        return "00000000"

device_id = get_device_id()

def load_config_file(device_id: str, CONFIG_FILE: str):
    default_config = {
        "device_id": device_id,
        "sms_number": "4169026589",
        "PI_number":"4161111111",
        "plmn": "302720",
        "earfcn":725,
        "ping_destination": "8.8.8.8",
        "LTE_B2_AT_Command": "AT+CNBP=0x40000000,0x0000000000000000000000000000000000000000000000000000000000000002,0x000000000000003F",
        "LTE_AllBand_AT_Command": "AT+CNBP=0x100200000EE80380,0x480000000000000000000000000000000000000000000042000007FFFFDF3FFF,0x000000000000003F",
        "PING_DESTINATION": "8.8.8.8",
        "apn": "ltemobile.apn",
        "sms_message":"test message",
        "ping_size": 64,
        "ping_count":10,
        "ping_timeout":12,
        "test_sms": False,
        "test_ping": False,
        "test_rf": False,
        "sms_times": 5,
        "ping_times": 30,
        "rf_times": 8,
        "use_random_gps":True,
        "plmn_mapping": {
            "rogersplmn": "302720",
            "stmplmn": "302723",
            "plmn_mapping": {
                "ROGERS ROGERS": "302720",
                "Rogers Wireless ROGERS": "302720",
                "ROGERS SPACEX SAT ROGERS": "302723",
                "SpaceX ROGERS": "302723",
                "ROGERS SATELLITE": "302723",
                "302 723 ROGERS": "302723"
            }
        }
    }
    try:
        if not os.path.exists(CONFIG_FILE):
            config = default_config
            os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
            with open(CONFIG_FILE, "w") as f:
                json.dump(config, f, indent=4)
            logger.info(f"Created default config file at {CONFIG_FILE}")
        else:
            with open(CONFIG_FILE, "r") as f:
                config = json.load(f)
        return config
    except (json.JSONDecodeError, ValueError) as e:
        logger.error(f"JSON error: {str(e)}. Falling back to default.")
        logger.error(f"Error loading config: {str(e)}. Falling back to default configuration.")
        config = default_config
        with open(CONFIG_FILE, "w") as f:
            json.dump(config, f, indent=4)
        logger.info(f"Overwrote {CONFIG_FILE} with default configuration")
        return config
    except Exception as e:
        logger.error(f"Unexpected error in load_config: {str(e)}")
        raise

def deep_merge(d1, d2):
    for k, v in d2.items():
        if k in d1 and isinstance(d1[k], dict) and isinstance(v, dict):
            deep_merge(d1[k], v)
        else:
            d1[k] = v
    return d1

def save_config(config: dict, CONFIG_FILE: str):
    try:
        if os.path.exists(CONFIG_FILE):
            with open(CONFIG_FILE, 'r') as f:
                existing_config = json.load(f)
        else:
            existing_config = {}

        updated_config = deep_merge(existing_config, config)

        with open(CONFIG_FILE, 'w') as f:
            json.dump(updated_config, f, indent=4)

        return True
    except Exception as e:
        logger.error(f"Error saving config: {e}")
        return False
