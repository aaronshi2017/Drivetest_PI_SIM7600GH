import sys
import serial  # For LTE module communication (e.g., Quectel or similar)
import serial.tools.list_ports
import time
from typing import Dict, Optional
import subprocess
import re

from sqlalchemy import null
from app.utils.logger import logger
from datetime import datetime
from app.modules.database_v1 import SessionLocal, RFTest, GPSData


class LTEModule:
    """
    Encapsulates LTE module operations for SMS, RF scan, ping, GPS.
    Initialize once and reuse for performance on Raspberry Pi.
    """
    def __init__(self,config):
        self.ser: Optional[serial.Serial] = None
        self.ser=self.init_serial()
        # self.PI_num=config["PI_number"]
        self.plmn=config["plmn"]
        self.LTE_B2_AT_Command = config["LTE_B2_AT_Command"]
        self.LTE_AllBand_AT_Command = config["LTE_AllBand_AT_Command"]
        self.PING_DESTINATION = config["PING_DESTINATION"]
        self.apn = config["apn"]
        self.rf_scan_times=config["rf_times"]
        self.sms_test_times=config["sms_times"]
        self.ping_test_times=config["ping_times"]
        self.B2=False

    def ping_interface(self, interface, destination="8.8.8.8", bytes_size=64, count=3, timeout=30):
        """
        Ping a destination with specified parameters.
        Args:
            interface (str): Network interface to use (e.g., 'usb0').
            destination (str): Target to ping (default: '8.8.8.8').
            bytes_size (int): Size of each ping packet in bytes (default: 64).
            count (int): Number of ping packets to send (default: 3).
            timeout (int): Timeout in seconds for each ping (default: 30).
        Returns:
            str: Ping output if successful, False if both attempts fail.
        """
        try:
            result = subprocess.run(
                ['ping', '-I', interface, '-s', str(bytes_size), '-c', str(count), destination],
                capture_output=True,
                text=True,timeout=timeout
            )
            logger.info(f"Ping via {interface} to {destination} output:\n{result.stdout}")
            if result.returncode == 0:
                return result.stdout
            else:
                logger.info(f"Ping via {interface} to {destination} failed: {result.stderr}")
                if destination == "8.8.8.8":
                    # If the first ping to 8.8.8.8 fails, try www.google.com
                    logger.info("Initial ping to 8.8.8.8 failed, attempting to ping www.google.com")
                    google_result = subprocess.run(
                        ['ping', '-I', interface, '-s', str(bytes_size), '-c', str(count), "www.google.com"],
                        capture_output=True,
                        text=True
                    )
                    logger.info(f"Ping via {interface} to www.google.com output:\n{google_result.stdout}")
                    if google_result.returncode == 0:
                        return google_result.stdout
                    else:
                        logger.info(f"Ping via {interface} to www.google.com failed: {google_result.stderr}")
                        if "Temporary failure in name resolution" in google_result.stderr:
                            logger.info("Temporary failure in name resolution when pinging www.google.com")
                        return False
                else:
                    return False
        except Exception as e:
            logger.error(f"Ping via {interface} to {destination} failed with exception: {str(e)}")
            return False


    def check_interface_exists(self, interface):
        """
        Check if the specified network interface exists and is present in the routing table.

        Args:
            interface (str): Network interface name (e.g., 'usb0', 'wlan0').
            handler (DataHandler): DataHandler instance for logging.

        Returns:
            bool: True if the interface exists and is in the routing table, False otherwise.
        """
        try:
            # Check if the interface exists using 'ip link show'
            result = subprocess.run(
                ["ip", "link", "show", interface], capture_output=True, text=True
            )
            if result.returncode != 0:
                logger.info(f"Interface {interface} does not exist: {result.stderr}")
                return False

            # Check if the interface is in the routing table
            route_result = subprocess.run(["ip", "route"], capture_output=True, text=True)
            routes = route_result.stdout
            if f"dev {interface}" in routes:
                logger.info(f"Interface {interface} found in routing table")
                return True
            else:
                logger.info(f"Interface {interface} exists but not in routing table")
                return False
        except Exception as e:
            logger.error(f"Error checking interface {interface}: {str(e)}")
            return False

    def reset_rndis(self):
        """
        Perform a full modem reset, network configuration, and connectivity check, handling serial port re-enumeration.

        Args:
            ser: An open serial.Serial object connected to the modem.
            target_plmn: String representing the target PLMN code (e.g., "302723").
            handler: DataHandler instance for logging and email notifications.
            lock_fd: File descriptor for the serial port lock.

        Returns:
            tuple: (bool, serial.Serial, file descriptor) - Success status, updated serial object, and updated lock_fd.
        """
        # Step 1: Ensure modem is ready
        logger.info("Checking modem readiness with AT+CPIN?...")
        response = self.send_at_command("AT+CPIN?", delay=1)
        if "+CPIN: READY" not in response:
            logger.info(f"Modem not ready: {response}")
            return False

        logger.info("Checking network registration with AT+CREG?...")
        response = self.send_at_command("AT+CREG?", delay=1)
        if "+CREG: 0,1" not in response and "+CREG: 0,5" not in response:
            logger.info("Modem not registered on network, cannot proceed with RNDIS switch")
            return False

        # Step 2: Send RNDIS switch command
        logger.info("Sending AT+CUSBPIDSWITCH=9011,1,1 to enable IP routing...")
        self.ser.write(b'AT+CUSBPIDSWITCH=9011,1,1\r')
        time.sleep(1)  # Give the modem a moment to respond with "OK"

        # Step 3: Expect serial port to disconnect
        logger.info("Expecting serial port to disconnect due to USB re-enumeration...")
        try:
            self.ser.close()
        except Exception as e:
            logger.error(f"Error closing serial port before re-enumeration: {str(e)}")

        # Step 5: Wait for serial port to reappear (up to 60 seconds)
        logger.info("Waiting for serial port to reappear...")
        start_time = time.time()
        new_ser = None
        while time.time() - start_time < 60:  # Increased to 60 seconds
            new_ser = self.init_serial()
            if new_ser is not None:
                logger.info("Serial port reappeared and reinitialized successfully")
                break
            logger.info("Serial port not yet available, waiting...")
            time.sleep(5)

        if new_ser is None:
            logger.info("Serial port did not reappear within 60 seconds")
            return False

        self.ser = new_ser

        # Step 6: Skip waiting for expected responses
        # Since init_serial() already confirmed the port is responsive with AT returning OK,
        # and we know usb0 should be present if the RNDIS switch succeeded, we can skip waiting for responses.
        logger.info("Skipping wait for expected responses, relying on usb0 presence and serial port responsiveness")

        # Step 7: Check for usb0
        logger.info("Checking IP routing table for usb0...")
        if not self.check_interface_exists("usb0"):
            logger.info("usb0 not found in IP routing table")
            return False

        # Step 8: Verify connectivity with ping
        logger.info(f"Pinging {self.PING_DESTINATION} via usb0...")
        if self.ping_interface("usb0", self.PING_DESTINATION):
            logger.info("Ping successful, RNDIS reset and network confirmed working!")
            return True

        logger.info("Ping failed, setting APN with AT+CGDCONT=1,\"IP\",\"ltemobile.apn\"...")
        response = self.send_at_command('AT+CGDCONT=1,"IP","ltemobile.apn"')
        if 'OK' not in response:
            logger.info("Failed to set APN")
            return False

        time.sleep(5)
        logger.info("Rechecking IP routing table after setting APN...")
        if not self.check_interface_exists("usb0"):
            logger.debug("usb0 still not found in IP routing table after setting APN")
            return False

        logger.info(f"Retrying ping to {self.PING_DESTINATION} via usb0...")
        if self.ping_interface("usb0", self.PING_DESTINATION):
            logger.info("Ping successful after setting APN, network now working!")
            return True
        else:
            logger.debug("Ping still failed after setting APN")
            return False


    def at_health(self, max_tries=5):
        max_cmgs_retries = max_tries
        for attempt in range(max_cmgs_retries):
            logger.log(f"Attempt {attempt + 1}/{max_cmgs_retries}: Check AT command")
            sleep_time = (attempt+1) * 5
            response = self.send_at_command('AT', delay=1, timeout=sleep_time)
            
            if 'OK' in response:
                logger.info(f"AT command successful on attempt {attempt + 1}")
                return True
            
            if '+CMTI' in response:
                logger.info(f"Received +CMTI notification: {response}. Clearing SMS storage.")
                # Clear SMS storage
                clear_response = self.send_at_command('AT+CMGD=1,4', delay=2, timeout=3)
                if 'OK' in clear_response:
                    logger.info("SMS storage cleared successfully. Retrying AT command.")
                    # Retry AT command immediately after clearing
                    response = self.send_at_command('AT', delay=1, timeout=3)
                    if 'OK' in response:
                        logger.info(f"AT command successful after clearing SMS on attempt {attempt + 1}")
                        return True
                    else:
                        logger.info(f"AT command failed after clearing SMS: {response}")
                else:
                    logger.info(f"Failed to clear SMS storage: {clear_response}")
            
            logger.info(f"AT command failed on attempt {attempt + 1}: {response}")
        
        logger.info(f"AT health check failed after {max_cmgs_retries} attempts")
        return False

    def self_num_update(self):
        # Query SIM number with AT+CNUM
        logger.info("Querying SIM number with AT+CNUM")
        response = self.send_at_command("AT+CNUM", delay=1, timeout=1)
        cnum_pattern = re.compile(r'\+CNUM:\s*"[^"]*","(\+\d+)",\d+')
        
        if "+CNUM" in response:
            match = cnum_pattern.search(response)
            if match:
                sim_number = match.group(1).lstrip('+')  # e.g., "14373392644"
                # own_number = smsnumber.lstrip('+')
                logger.info(f"Retrieved SIM number: {sim_number}")
                # self.PI_num=sim_number
                return sim_number
            else:
                logger.info(f"Failed to parse AT+CNUM response: {response}")
                return None
        else:
            logger.info(f"No valid AT+CNUM response: {response}")
            return None 


    def initialize_module(self, config):
        """
        Initialize the LTE module (modem configuration, APN, GPS, etc.).

        Args:
            ser (serial.Serial): Serial connection to the modem.
            b2_enabled (bool): Whether to enable B2 band.
            targetplmn (str): Target PLMN to attach to.
            config (dict): Configuration dictionary.
            handler (DataHandler): DataHandler instance for logging and email.
            lock_fd: File descriptor for the serial port lock.

        Returns:
            tuple: (bool, serial.Serial, file descriptor) - Success status, updated serial object, and updated lock_fd.
        """

        if config["plmn"]=="302723":
            self.B2=True
        
        # Basic AT commands to ensure modem is responsive
        logger.info("Check modem response:")
        self.send_at_command("AT")

        logger.info("Enable modem AT echo:")
        self.send_at_command("ATE1")  # Enable echo

        # Force to LTE only
        logger.info("Force LTE only")
        self.send_at_command("AT+CNMP=38")

        # Set B2
        if self.B2:
            logger.info("Set to B2 only")
            self.send_at_command(self.LTE_B2_AT_Command, delay=2)
        else:
            logger.info("Set to all bands")
            self.send_at_command(self.LTE_AllBand_AT_Command, delay=2)

        # Configure IPv4 and APN
        logger.info("Configuring IPv4 and APN:")
        self.send_at_command(f'AT+CGDCONT=1,"IP","{self.apn}"', delay=1)

        # Confirm APN and IP
        logger.info("Print out the configured IP and APN")
        self.send_at_command("at+cgdcont?", delay=2)
               
        # Set SMS message format to text mode
        logger.info("Setting SMS text mode with AT+CMGF=1")
        response = self.send_at_command('AT+CMGF=1', delay=1, timeout=5)
        if "OK" not in response:
            logger.info(f"Failed to set SMS text mode: {response}")
            return False
        
        # Configure SMS storage to modem memory
        logger.info("Configuring SMS storage to modem memory with AT+CPMS=\"ME\",\"ME\",\"ME\"")
        response = self.send_at_command('AT+CPMS="ME","ME","ME"', delay=1, timeout=5)
        if "OK" not in response:
            logger.info(f"Failed to configure SMS storage: {response}")
            return False
        
        # Configure SMS notifications to prevent storing messages
        logger.info("Configuring SMS notifications with AT+CNMI=2,1,0,0,0")
        response = self.send_at_command('AT+CNMI=2,1,0,0,0', delay=1, timeout=5)
        if "OK" not in response:
            logger.info(f"Failed to configure SMS notifications: {response}")
            return False
        
        # Configure SMS status report
        logger.info("Configuring SMS status report with at+csmp=49,167,0,0")
        response = self.send_at_command('at+csmp=49,167,0,0', delay=1, timeout=5)
        if "OK" not in response:
            logger.info(f"Failed to configure SMS status report: {response}")
            return False
            
        # Clear all existing SMS to prevent SMS FULL
        logger.info("Clearing all SMS with AT+CMGD=1,4")
        response = self.send_at_command('AT+CMGD=1,4', delay=2, timeout=5)
        if "OK" not in response:
            logger.info("Failed to clear SMS")
            return False
                
        # Print out IP address
        logger.info("Print out the assigned IP address")
        self.send_at_command("at+cgpaddr=1", delay=2)

        # Print out how many sessions setup
        logger.info("Print out the connected sessions:")
        self.send_at_command("at+cgact?", delay=2)

        # Ensure modem is ready for SIM card
        logger.info("Ensuring modem is ready for SIM card")
        response = self.send_at_command("AT+CPIN?", delay=2)
        if "+CPIN: READY" not in response:
            logger.info(f"SIM not ready: {response}")
            return False

        response = self.send_at_command("AT+CREG?", delay=2)
        if "+CREG: 0,1" not in response and "+CREG: 0,5" not in response:
            logger.info("Modem not registered on network, cannot proceed with RNDIS switch")
            return False

        response=self.send_at_command("AT+COPS=2",delay=2,timeout=30)
        time.sleep(10)
        response = self.send_at_command(f'AT+COPS=1,2,{self.plmn},7',delay=5,timeout=30)
        time.sleep(10)
        # if "OK" not in response:
        #     logger.info(f"Not attach to network: {response}")
        #     return False

        if not self.check_interface_exists("usb0"):
            logger.info("usb0 not found, attempting RNDIS reset...")
            if not self.reset_rndis():
                logger.info("Failed in reconfiguring usb0!")
                return False
            logger.info("usb0 is successfully recovered!")
        else:
            if not self.ping_interface("usb0", self.PING_DESTINATION):
                logger.info(f"Ping to {self.PING_DESTINATION} via usb0 failed.")
            else:
                logger.info(f"Ping to {self.PING_DESTINATION} via usb0 succeeded.")

        # Set usb0 priority to 600 if cellular is used
        # logger.info("Setting usb0 routing priority...")
        # if not set_interface_priority("usb0", 600, handler):
        #     logger.info("Failed to set usb0 priority, continuing anyway")
        # else:
        #     logger.info("Successfully set usb0 priority to 600")

        # Log final routing table for confirmation
        route_result = subprocess.run(["ip", "route"], capture_output=True, text=True)
        logger.info(f"Final routing table after initialization:\n{route_result.stdout}")

        return True

    def init_serial(self):
        """Initialize serial port from very begining, checking only /dev/ttyUSB2 and /dev/ttyUSB3. Retry for 1 hour if no ports are found."""
        max_retry_duration = 3600  # 1 hour in seconds
        retry_interval = 300  # 5 minutes in seconds
        start_time = time.time()

        while time.time() - start_time < max_retry_duration:
            available_ports = [port.device for port in serial.tools.list_ports.comports() if port.device in ['/dev/ttyS0', '/dev/ttyUSB2', '/dev/ttyUSB3']]
            logger.info(f"Found ports: {available_ports}")

            if available_ports:
                for port in available_ports:
                    ser = self.init_serialport(port, baud=115200, max_retries=3, retry_interval=10)
                    if ser:
                        logger.info(f"Successfully initialized serial port: {port}")
                        return ser
                logger.warning("All available ports failed!")
            else:
                logger.warning("No serial ports found. Retrying in 5 minutes...")

            if time.time() - start_time >= max_retry_duration:
                logger.error("No serial ports found after 1 hour. Exiting program.")
                sys.exit(1)

            time.sleep(retry_interval)

        logger.error("No serial ports found after 1 hour. Exiting program.")
        sys.exit(1)

    def send_at_command(self, command, ser=None, delay=1, timeout=5, is_sms_command=False):
        """Send an AT command and return the response as a clean string."""
        global sms_test_active
        current_ser = ser if ser else self.ser
        if not current_ser or not current_ser.is_open:
            logger.info("Serial port is not open")
            return ""
        try:
            if not current_ser or not current_ser.is_open:
                logger.info("Serial port is not open")
                return ""
            
            # Clear buffers before sending command
            current_ser.flush()
            current_ser.reset_input_buffer()
            current_ser.reset_output_buffer()

            # Send command
            logger.info(f"Sending command: {command.strip()}")
            command_to_send = command.strip() + '\r\n'
            current_ser.write(command_to_send.encode())

            # Wait for initial delay
            time.sleep(delay)
            
            # Read response with robust handling
            response = []
            start_time = time.time()
            while time.time() - start_time < timeout:
                if current_ser.in_waiting > 0:
                    line = current_ser.readline().decode(errors='ignore').strip()
                    if line:
                        response.append(line)
                        # Handle unsolicited SMS messages only if not an SMS command
                        if not is_sms_command and (line.startswith('+CMTI') or line in ('+SMS FULL', 'SMS DONE')):
                            logger.log(f"Unsolicited SMS message detected: {line}")
                            # Send signal for unsolicited SMS
                            return "UNSOLICITED_SMS_DETECTED"
                        # Select indicators based on is_sms_command
                        indicators = ['OK', 'ERROR', '+CMS', '+CMGS'] if is_sms_command else ['OK', 'ERROR']
                        # Check for complete response
                        if any(indicator in line for indicator in indicators):
                            logger.info(f"Complete response received: {line}")
                            break
                        if is_sms_command and '>' in line:
                            logger.log("SMS input prompt received, continuing to wait for final response")
                time.sleep(0.5)  # Polling interval for responsiveness

            # Clear remaining buffer to avoid stale data
            current_ser.reset_input_buffer()
            logger.info(f"Raw AT response: {response}")

            # Process response
            if not response:
                if not is_sms_command:
                    logger.error("No response received, wait 5 mins for AT port to respond")
                    time.sleep(300)
                return ""

            # Filter out command echo and irrelevant lines
            clean_response = []
            for line in response:
                if line == command.strip() or line.startswith('AT') or line.startswith('>'):  # Skip echo
                    continue
                if line.startswith('+CMTI') or line in ('+SMS FULL', 'SMS DONE'):  # Skip unsolicited messages
                    logger.info(f"Unsolicited message ignored: {line}")
                    continue
                # if line == '>' and is_sms_command:  # Include > for SMS commands
                #     clean_response.append(line)
                # elif line in ('OK', 'ERROR') or line.startswith(('+CMS ERROR', '+CME ERROR', '+CMGS:')):  # Handle status and data lines
                else:
                    clean_response.append(line)
                
            # Join response lines
            final_response = '\n'.join(clean_response).strip()
            logger.info(f"Processed response: {final_response}")
        
            if not final_response:
                if not is_sms_command:
                    logger.debug("No response received, wait 5 mins for AT port to respond")
                    time.sleep(300)
            return final_response

        except Exception as e:
            logger.error(f"Error sending command {command.strip()}: {str(e)}")
            if "Input/output error" in str(e):
                # adding handling logic
                pass
            sms_test_active = False  # Reset flag on error
            return ""
        
    def init_serialport(self, port, baud=115200, max_retries=3, retry_interval=5):
        """Initialize serial port when port is in abnormal status, checking only /dev/ttyUSB2 and /dev/ttyUSB3."""

        for attempt in range(max_retries):
            logger.info(f"Attempt {attempt + 1}/{max_retries} - Checking ports: {port}")
            ser = None
            try:
                ser = serial.Serial(
                    port=port,
                    baudrate=baud,
                    parity=serial.PARITY_NONE,
                    stopbits=serial.STOPBITS_ONE,
                    bytesize=serial.EIGHTBITS,
                    timeout=2,
                    rtscts=True
                )
                ser.flushInput()
                ser.flushOutput()
                logger.info(f"Opened {port} at {baud} baud")
                response = self.send_at_command("AT", ser=ser, delay=1)
                if response == "UNSOLICITED_SMS_DETECTED":
                    logger.info(f"Unsolicited SMS messages detected on {port}, clearing SMS memory")
                    # Clear SMS memory with AT+CMGD=1,4
                    clear_response = self.send_at_command("AT+CMGD=1,4", delay=1)
                    if "OK" in clear_response:
                        logger.info(f"SMS memory cleared on {port}")
                        # Retry AT command until OK is received
                        max_at_retries = 3
                        for at_attempt in range(max_at_retries):
                            retry_response = self.send_at_command("AT", delay=1)
                            if "OK" in retry_response:
                                logger.info(f"{port} is responsive after clearing SMS")
                                return ser
                            logger.info(f"Retry {at_attempt + 1}/{max_at_retries} failed, no OK response")
                            time.sleep(retry_interval)
                        logger.warning(f"{port} not responsive after clearing SMS")
                        ser.close()
                        return None
                elif "OK" in response:
                    logger.info(f"{port} is responsive")
                    return ser
                elif ">" in response:
                    logger.info(f"{port} is in SMS mode!")
                    self.send_at_command('\x1A', delay=2)
                    if "OK" in self.send_at_command("AT", delay=1):
                        logger.info(f"{port} is responsive")
                        return ser
                    else:
                        logger.warning(f"{port} not responsive")
                        ser.close()
                        return None
                else:
                    logger.warning(f"{port} not responsive")
                    ser.close()
                    return None
                    
            except serial.SerialException as e:
                logger.warning(f"Failed to open {port}: {str(e)}")
                if ser:
                    ser.close()
            except Exception as e:
                logger.error(f"Error testing {port}: {str(e)}")
                if ser:
                    ser.close()
            if attempt < max_retries - 1:
                logger.info("No responsive ports found, retrying...")
                time.sleep(retry_interval)

        logger.warning("Max retries reached. No responsive ports found.")
        return None

    # def sms_test(self, phone_number: str, message: str) -> Dict[str, any]:
    #     """Send/test SMS via AT commands."""
    #     try:
    #         self._send_at('AT+CMGF=1')  # Text mode
    #         self._send_at(f'AT+CMGS="{phone_number}"')
    #         self.ser.write((message + chr(26)).encode())  # Ctrl+Z to send
    #         response = self._send_at('AT')  # Dummy to flush
    #         return {"success": True, "response": response}
    #     except Exception as e:
    #         return {"success": False, "error": str(e)}

    # def rf_scan(self, test_id: int = None) -> None:
    #     """Scan RF signal (e.g., strength, bands) and save results to database."""
    #     session = SessionLocal()
    #     logger.log_test_result("rf_scan", f"Starting RF scan with {self.rf_scan_times} attempts")
    #     rf_data_list = []
    #     try:
    #         RF_SCAN_num = self.rf_scan_times
    #         for num in range(RF_SCAN_num):
    #             data = {
    #                 "test_id": test_id,
    #                 "timestamp": datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
    #                 "system_mode": "N/A",
    #                 "operation_mode": "N/A",
    #                 "mcc_mnc": "N/A",
    #                 "tac": "N/A",
    #                 "scellid": "N/A",
    #                 "pcellid": "N/A",
    #                 "frequency_band": "N/A",
    #                 "earfcn": "N/A",
    #                 "dl_bandwidth_mhz": "N/A",
    #                 "ul_bandwidth_mhz": "N/A",
    #                 "rsrq_db": "N/A",
    #                 "rsrp_dbm": "N/A",
    #                 "rssi_dbm": "N/A",
    #                 "rssnr_db": "N/A",
    #                 "result": "fail"
    #             }

    #             # Send AT+CPSI? command
    #             response = self.send_at_command('AT+CPSI?', delay=1,timeout=120)#adding more time for timeout
    #             logger.log_test_result("rf_scan",f"RF scan {num + 1}/{RF_SCAN_num} response: {response}")

    #             if "+CPSI" in response:
    #                 try:
    #                     cpsi_line = next(line for line in response.split('\n') if line.startswith('+CPSI:'))
    #                     parts = cpsi_line.split(':', 1)[1].strip().split(',')
    #                     parts = [part.strip() for part in parts]

    #                     if "NO SERVICE" in cpsi_line:
    #                         logger.info(f"RF scan {num + 1} failed: NO SERVICE detected")
    #                         data.update({
    #                             'system_mode': "No Network Service",
    #                             'operation_mode': parts[1] if len(parts) > 1 else 'N/A',
    #                             'result': 'fail'
    #                         })
    #                     elif len(parts) >= 14:
    #                         tac_value = parts[3]
    #                         tac_decimal = int(tac_value, 16) if tac_value.startswith('0x') else 'N/A'
    #                         bandwidth_map = {0: 1.4, 1: 3, 2: 5, 3: 10, 4: 15, 5: 20}
    #                         try:
    #                             rsrp = float(parts[11]) / 10 if parts[11].lstrip('-').replace('.', '', 1).isdigit() else 'N/A'
    #                         except (ValueError, IndexError) as e:
    #                             rsrp = 'N/A'
    #                             logger.log_test_result("rf_scan", f"Error parsing RSRP: {e}")
    #                         data.update({
    #                             'system_mode': parts[0],
    #                             'operation_mode': parts[1],
    #                             'mcc_mnc': parts[2],
    #                             'tac': tac_decimal,
    #                             'scellid': parts[4],
    #                             'pcellid': int(parts[5]) if parts[5].isdigit() else 'N/A',
    #                             'frequency_band': parts[6],
    #                             'earfcn': int(parts[7]) if parts[7].isdigit() else 'N/A',
    #                             'dl_bandwidth_mhz': bandwidth_map.get(int(parts[8]), 'N/A') if len(parts) > 8 and parts[8].isdigit() else 'N/A',
    #                             'ul_bandwidth_mhz': bandwidth_map.get(int(parts[9]), 'N/A') if len(parts) > 9 and parts[9].isdigit() else 'N/A',
    #                             'rsrq_db': float(parts[10]) / 10 if parts[10].lstrip('-').replace('.', '', 1).isdigit() else 'N/A',
    #                             'rsrp_dbm': rsrp,
    #                             'rssi_dbm': float(parts[12]) / 10 if parts[12].lstrip('-').replace('.', '', 1).isdigit() else 'N/A',
    #                             'rssnr_db': float(parts[13]) if parts[13].lstrip('-').replace('.', '', 1).isdigit() else 'N/A',
    #                             'result': 'success'
    #                         })

    #                         if data['earfcn'] != 725:
    #                             logger.log_test_result("rf_scan", f"RF scan {num + 1} reports non STM signal, {data['mcc_mnc']}, test fails!")
    #                             data.update({
    #                                 'system_mode': "Non-STM PLMN",
    #                                 'result': 'fail'
    #                             })

    #                         logger.log_test_result("rf_scan", f"RF scan {num + 1} completed successfully")
    #                     else:
    #                         logger.log_test_result("rf_scan", f"RF scan {num + 1} unexpected CPSI response format: {response}")
    #                         data.update({'system_mode': response, 'result': 'fail'})
    #                 except Exception as e:
    #                     logger.log_test_result("rf_scan", f"RF scan {num + 1} error parsing CPSI response: {e}")
    #                     data.update({'system_mode': "Parse Error", 'result': 'fail'})
    #             else:
    #                 logger.log_test_result("rf_scan", f"RF scan {num + 1} no valid CPSI data received: {response}")
    #                 data.update({'system_mode': "No RF Data", 'result': 'fail'})

    #             rf_record = RFTest(**data)
    #             session.add(rf_record)
    #             session.commit()
    #             rf_data_list.append(data)

    #             logger.log_test_result("rf_scan", f"RF scan {num + 1}/{RF_SCAN_num} saved to DB")
    #             time.sleep(0.1)

    #     except Exception as e:
    #         logger.log_test_result("rf_scan", f"Error executing RF scan test: {e}")
    #         session.rollback()
    #     finally:
    #         session.close()
    #         return rf_data_list

    # def ping_test(self, host: str = '8.8.8.8', count: int = 4) -> Dict[str, any]:
    #     """Ping test; assumes LTE module supports AT+PING or fallback to subprocess."""
    #     try:
    #         # If module supports: self._send_at(f'AT+PING="{host}",{count}')
    #         # Fallback: Use os/subprocess (import os; os.system(f'ping -c {count} {host}'))
    #         import subprocess
    #         result = subprocess.run(['ping', '-c', str(count), host], capture_output=True, text=True)
    #         output = result.stdout
    #         avg_latency = float(output.split('avg')[1].split('/')[1]) if 'avg' in output else None
    #         return {"avg_latency": avg_latency, "packet_loss": 0 if result.returncode == 0 else 100}
    #     except Exception as e:
    #         return {"error": str(e)}

    # """ GPS related functions """        

    # def gps_retrieve(self, test_id: int = None) -> Dict:
    #     response = self.send_at_command("AT+CGPSINFO", delay=2)
    #     if response is None:
    #         logger.log_test_result("gps_scan", "No response from modem")
    #         return {}
    #     gps_data = self._parse_gps_response(response, test_id)
    #     if gps_data:
    #         self._save_gps_to_db(gps_data)
    #         logger.log_test_result("gps_scan", f"Saved GPS data: {gps_data}")
    #     else:
    #         logger.log_test_result("gps_scan", f"No valid GPS fix. Response: {response}")
    #     return gps_data

    # # -----------------------------
    # # 🔹 Helper functions
    # # -----------------------------
    # def _parse_gps_response(self, response: str, test_id: int = None) -> dict | None:
    #     """Parse AT+CGPSINFO response and return gps_data dict or None."""
    #     if "+CGPSINFO" not in response:
    #         return None

    #     try:
    #         parts = response.split(":")[1].strip().split(",")
    #         if len(parts) < 4 or not parts[0].strip() or not parts[2].strip():
    #             return None  # No valid fix

    #         latitude = f"{parts[0]},{parts[1]}"
    #         longitude = f"{parts[2]},{parts[3]}"

    #         return {
    #             "test_id": test_id,
    #             "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    #             "latitude": latitude,
    #             "longitude": longitude,
    #             "latitude_decimal": self._convert_to_decimal(latitude, True),
    #             "longitude_decimal": self._convert_to_decimal(longitude, False),
    #         }
    #     except Exception as e:
    #         logger.log_test_result("gps_scan", f"Error parsing GPS response: {e}")
    #         return None

    # def _convert_to_decimal(self, coord: str, is_latitude=True) -> float | None:
    #     """Convert NMEA format to decimal degrees."""
    #     try:
    #         value, direction = coord.split(",")
    #         degrees = int(value[:2]) if is_latitude else int(value[:3])
    #         minutes = float(value[2:])
    #         decimal = degrees + (minutes / 60)
    #         if direction in ["S", "W"]:
    #             decimal *= -1
    #         return round(decimal, 6)
    #     except Exception:
    #         return None

    # def _save_gps_to_db(self, gps_data: dict) -> None:
    #     """Save parsed GPS data into DB."""
    #     session = SessionLocal()
    #     try:
    #         gps_record = GPSData(**gps_data)
    #         session.add(gps_record)
    #         session.commit()
    #     except Exception as e:
    #         logger.log_test_result("gps_scan", f"DB error while saving GPS data: {e}")
    #         session.rollback()
    #     finally:
    #         session.close()

    def close(self) -> None:
        """Clean up serial connection."""
        if self.ser and self.ser.is_open:
            self.ser.close()
            self.ser = None

# Example usage: Instantiate in services/gps_service.py
# lte = LTEModule()
# Then call lte.gps_retrieve() in service functions