from pickle import TRUE
import re
from app.modules.lte_module import LTEModule
from app.modules.database import SessionLocal, RFTest, SMSTest, PingTest, GPSData
from sqlalchemy.orm import Session
from typing import Dict, List
from app.utils.logger import logger
from datetime import datetime
import subprocess
import time
from app.utils.websocket_manager import active_connections, broadcast_message

class TestService:
    def __init__(self, config):
        self.lte = LTEModule(config)
        self.config = config
        self.device_id = config["device_id"]
        
    def run_ping_test(self,test_id: int=None, PING_num:int=1) -> List:

        session = SessionLocal()
        ping_data_list=[]
        count=self.config["ping_count"]
        bytes_size=self.config["ping_size"]
        timeout=self.config["ping_timeout"]
        destination=self.config["PING_DESTINATION"]
        interface="usb0"
        logger.info(f"Starting ping test with {PING_num} attempts")
        try:
            for num in range(PING_num):               
                ping_data = {
                    "test_id": test_id,
                    "timestamp": datetime.now(),
                    "packets_transmitted": "N/A",
                    "packets_received": "N/A",
                    "packet_loss_percent": "N/A",
                    "time_ms": "N/A",
                    "rtt_min_ms": "N/A",
                    "rtt_avg_ms": "N/A",
                    "rtt_max_ms": "N/A",
                    "rtt_mdev_ms": "N/A",
                    "result": "fail"                         
                }
                logger.info(f"Starting ping the {num} test")
                result = subprocess.run(
                    ['ping', '-I', interface, '-s', str(bytes_size), '-c', str(count), destination],
                    capture_output=True,
                    text=True,
                    timeout=timeout
                    )
                logger.info(f"Raw ping output: {result.stdout}")
                try:
                    ping_output = result.stdout

                    # Parse summary line (e.g., "10 packets transmitted, 0 received, 100% packet loss, time 9201ms")
                    # summary_match = re.search(r'(\d+) packets transmitted, (\d+) received, (?:\+(\d+) errors, )?(\d+)% packet loss, time (\d+)ms', ping_output)
                    summary_match = re.search(r'(?P<tx>\d+) packets transmitted, (?P<rx>\d+) received,(?: \+\d+ errors,)? (?P<loss>\d+)% packet loss, time (?P<time>\d+)ms',ping_output)
                
                    if not summary_match:
                        logger.info(f"Ping test {num} failed to parse summary line: {ping_output.splitlines()[-2]}")
                        ping_data_list.append(ping_data)

                    packets_transmitted = summary_match.group('tx')
                    packets_received = summary_match.group('rx')
                    packet_loss = summary_match.group('loss')
                    time_ms = summary_match.group('time')

                    packet_loss_value = max(0, min(100, float(packet_loss)))

                    ping_data.update({
                        'packets_transmitted': packets_transmitted,
                        'packets_received': packets_received,
                        'packet_loss_percent': str(int(packet_loss_value)),
                        'time_ms': time_ms
                    })

                    # Parse RTT stats if packets were received
                    if int(packets_received) > 0:
                        rtt_match = re.search(r'rtt min/avg/max/mdev = ([\d.]+)/([\d.]+)/([\d.]+)/([\d.]+) ms', ping_output)
                        if rtt_match:
                            ping_data.update({
                                'rtt_min_ms': rtt_match.group(1),
                                'rtt_avg_ms': rtt_match.group(2),
                                'rtt_max_ms': rtt_match.group(3),
                                'rtt_mdev_ms': rtt_match.group(4)
                            })
                            if packet_loss_value < 100:
                                ping_data.update({'result': 'success'})
                        else:
                            logger.info(f"Ping test {num} failed to parse RTT line")

                    logger.info(f"Ping test {num} done!")
                except Exception as e:
                    logger.error(f"Error parsing ping test {num} output: {str(e)}")
                finally:
                    ping_record = PingTest(device_id=self.device_id, **ping_data)
                    session.add(ping_record)
                    session.commit()
                    ping_data_list.append(ping_data)

                logger.info(f"Ping Test {num + 1}/{PING_num} saved to DB")
                time.sleep(0.1)

        except Exception as e:
            logger.error(f"Ping test {num} via {interface} to '{destination}' failed with exception: {str(e)}")
            session.rollback()
        finally:            
            session.close()
            return ping_data_list

    def run_rf_test(self, test_id: int = None, RF_SCAN_num:int =1 ) -> List:
        """Scan RF signal (e.g., strength, bands) and save results to database."""
        session = SessionLocal()
        logger.info(f"Starting RF scan with {RF_SCAN_num} attempts")
        rf_data_list = []
        try:
            for num in range(RF_SCAN_num):
                data = {
                    "test_id": test_id,
                    "timestamp": datetime.now(),
                    "system_mode": "N/A",
                    "operation_mode": "N/A",
                    "mcc_mnc": "N/A",
                    "tac": "N/A",
                    "scellid": "N/A",
                    "pcellid": "N/A",
                    "frequency_band": "N/A",
                    "earfcn": "N/A",
                    "dl_bandwidth_mhz": "N/A",
                    "ul_bandwidth_mhz": "N/A",
                    "rsrq_db": "N/A",
                    "rsrp_dbm": "N/A",
                    "rssi_dbm": "N/A",
                    "rssnr_db": "N/A",
                    "result": "fail"
                }

                # Send AT+CPSI? command
                response = self.lte.send_at_command('AT+CPSI?', delay=1,timeout=120)#adding more time for timeout
                logger.info(f"RF scan {num + 1}/{RF_SCAN_num} response: {response}")

                if "+CPSI" in response:
                    try:
                        cpsi_line = next(line for line in response.split('\n') if line.startswith('+CPSI:'))
                        parts = cpsi_line.split(':', 1)[1].strip().split(',')
                        parts = [part.strip() for part in parts]

                        if "NO SERVICE" in cpsi_line:
                            logger.info(f"RF scan {num + 1} failed: NO SERVICE detected")
                            data.update({
                                'system_mode': "No Network Service",
                                'operation_mode': parts[1] if len(parts) > 1 else 'N/A',
                                'result': 'fail'
                            })
                        elif len(parts) >= 14:
                            tac_value = parts[3]
                            tac_decimal = int(tac_value, 16) if tac_value.startswith('0x') else 'N/A'
                            bandwidth_map = {0: 1.4, 1: 3, 2: 5, 3: 10, 4: 15, 5: 20}
                            try:
                                rsrp = float(parts[11]) / 10 if parts[11].lstrip('-').replace('.', '', 1).isdigit() else 'N/A'
                            except (ValueError, IndexError) as e:
                                rsrp = 'N/A'
                                logger.error(f"Error parsing RSRP: {e}")
                            data.update({
                                'system_mode': parts[0],
                                'operation_mode': parts[1],
                                'mcc_mnc': parts[2],
                                'tac': tac_decimal,
                                'scellid': parts[4],
                                'pcellid': int(parts[5]) if parts[5].isdigit() else 'N/A',
                                'frequency_band': parts[6],
                                'earfcn': int(parts[7]) if parts[7].isdigit() else 'N/A',
                                'dl_bandwidth_mhz': bandwidth_map.get(int(parts[8]), 'N/A') if len(parts) > 8 and parts[8].isdigit() else 'N/A',
                                'ul_bandwidth_mhz': bandwidth_map.get(int(parts[9]), 'N/A') if len(parts) > 9 and parts[9].isdigit() else 'N/A',
                                'rsrq_db': float(parts[10]) / 10 if parts[10].lstrip('-').replace('.', '', 1).isdigit() else 'N/A',
                                'rsrp_dbm': rsrp,
                                'rssi_dbm': float(parts[12]) / 10 if parts[12].lstrip('-').replace('.', '', 1).isdigit() else 'N/A',
                                'rssnr_db': float(parts[13]) if parts[13].lstrip('-').replace('.', '', 1).isdigit() else 'N/A',
                                'result': 'success'
                            })

                            if data['earfcn'] not in self.config["earfcn"]:
                                logger.error(f"RF scan {num + 1} reports non STM signal, {data['mcc_mnc']}, test fails!")
                                data.update({
                                    'system_mode': "Non-STM PLMN",
                                    'result': 'fail'
                                })

                            logger.info(f"RF scan {num + 1} completed successfully")
                        else:
                            logger.error(f"RF scan {num + 1} unexpected CPSI response format: {response}")
                            data.update({'system_mode': response, 'result': 'fail'})
                    except Exception as e:
                        logger.error(f"RF scan {num + 1} error parsing CPSI response: {e}")
                        data.update({'system_mode': "Parse Error", 'result': 'fail'})
                else:
                    logger.error(f"RF scan {num + 1} no valid CPSI data received: {response}")
                    data.update({'system_mode': "No RF Data", 'result': 'fail'})

                rf_record = RFTest(device_id=self.device_id, **data)
                session.add(rf_record)
                session.commit()
                rf_data_list.append(data)

                logger.info(f"RF scan {num + 1}/{RF_SCAN_num} saved to DB")
                time.sleep(0.1)

        except Exception as e:
            logger.error(f"Error executing RF scan test: {e}")
            session.rollback()
        finally:
            session.close()
            return rf_data_list
        
    def run_sms_test(self, test_id:int=None,sms_test_times:int =1 ) -> List:
        session = SessionLocal()
        sms_number=self.config["sms_number"]
        sms_number = sms_number.lstrip('+')  # For comparison (e.g., "14373392644")
        # Track processed SMS indices to avoid duplicates
        # processed_indices = set()
        SMS_ID=0 # use SMS_ID to track SMS identity 

        # def decode_timestamp(scts):
        #     """Decode the Service Center Timestamp (SCTS) to a timezone-aware datetime string."""
        #     match = re.match(r"(\d{2})/(\d{2})/(\d{2}),(\d{2}):(\d{2}):(\d{2})([+-]\d{2})", scts)
        #     if not match:
        #         raise ValueError(f"Invalid SCTS format: {scts}")
            
        #     year = int(match.group(1)) + 2000  # YY to YYYY (e.g., 25 → 2025)
        #     month = int(match.group(2))
        #     day = int(match.group(3))
        #     hour = int(match.group(4))
        #     minute = int(match.group(5))
        #     second = int(match.group(6))
            
        #     local_time = datetime(year, month, day, hour, minute, second)
        #     local_time_str = local_time.strftime("%Y-%m-%d %H:%M:%S")
            
        #     return local_time_str
        
        # def read_sms(line, expected_message, expected_number):
        #     """Read SMS at given index and verify it matches the sent message and number."""
        #     logger.log_test_result(f"Reading received SMS from notification: {line}")
        #     parts = line.split(',')
        #     if len(parts) >= 2 and parts[1].strip():
        #         message_index = parts[1].strip()
                
        #         # Skip if index already processed
        #         if message_index in processed_indices:
        #             logger.log_test_result(f"Skipping duplicate SMS notification for index {message_index}")
        #             return None
                
        #         response = self.lte.send_at_command(f"AT+CMGRD={message_index}", delay=1, timeout=5)
        #         if not response or "+CMS ERROR" in response:
        #             logger.log_test_result(f"Failed to read SMS at index {message_index}: {response}")
        #             processed_indices.add(message_index)  # Mark as processed to avoid re-processing
        #             return None
                
        #         response_lines = response.split('\n')
        #         cmgr_pattern = re.compile(r'\+CMGRD:\s*"([^"]+)","([^"]+)",("[^"]*"),"(.*?)"')
        #         result = {"status": None, "send_to": None, "timestamp": None, "message": None,"self_verified":None}
                
        #         for i, line in enumerate(response_lines):
        #             match = cmgr_pattern.match(line.strip())
        #             if match:
        #                 result["status"] = match.group(1)
        #                 result["send_to"] = match.group(2).lstrip("+")
        #                 result["timestamp"] = match.group(4)
                        
        #                 if i + 1 < len(response_lines) and response_lines[i + 1].strip() != "OK":
        #                     result["message"] = response_lines[i + 1].strip()
                        
        #                 if result["timestamp"]:
        #                     try:
        #                         result["timestamp"] = decode_timestamp(result["timestamp"])
        #                     except ValueError as e:
        #                         logger.log_test_result(f"Error decoding timestamp: {e}")
        #                         result["timestamp"] = "Invalid"
                                
        #                 processed_indices.add(message_index)  # Mark as processed
                        
        #                 if (result["send_to"] == expected_number and 
        #                     result["message"] == expected_message):
        #                     result["self_verified"] = "success"
        #                     logger.log_test_result(f"Self-SMS verified: sender={result['send_to']}, message={result['message']}")
        #                 else:
        #                     result["self_verified"] = f"fail (sender={result['send_to']}, expected={expected_number}; message={result['message']}, expected={expected_message})"
        #                     logger.log_test_result(f"Self-SMS verification failed: {result['self_verified']}")
                        
        #                 return result
        #         logger.log_test_result(f"Failed to parse SMS response: {response}")
        #         return None
        #     else:
        #         logger.log_test_result(f"Invalid SMS notification: {line}")
        #         return None

        sms_data_list = []    
        for test_iter in range(sms_test_times):
            message = f"{self.config['sms_message']}:{SMS_ID}"  # e.g., "test message:123"
           
            sms_data = {
                "test_id": test_id,
                "timestamp": datetime.now(),
                "send_start_time": None,
                "send_end_time": None,
                "result":"fail",
                "test_info":"N/A"
            }
            
            attempts = 0
            max_attempts = 10  # Maximum number of attempts
            max_window = 300  # 300-seconds window
            test_start_time = time.time()
            success = False
            # pending_sms = []  # Store pending +CMTI notifications
            cumulative_sleep_time = 0  # Track total sleep time
            
            # Clear SMS storage
            response = self.lte.send_at_command('AT+CMGD=1,4', delay=2, timeout=120)
            if "OK" not in response:
                sms_data.update({'test_info': f'SMS deletion failure: {response}'})
                logger.info("SMS deletion failed, retrying")
                time.sleep(1)  # Brief delay before retry
                continue
            
            # # Clear processed indices for new test iteration
            # processed_indices.clear()
            
            while time.time() - test_start_time < max_window and not success and attempts < max_attempts:
                attempts += 1
                logger.info(f"Attempt {attempts} for SMS test ID {SMS_ID} (test {test_iter + 1}/{sms_test_times})")
                
                try:
                    # Send SMS
                    response = self.lte.send_at_command(f'AT+CMGS="{sms_number}"',delay=1, timeout=120, is_sms_command=True)
                    self.lte.ser.write(f"{message}\r\n".encode())
                    self.lte.ser.write(b'\x1A')
                    sending_start_time = datetime.now()
                    if attempts == 1:
                        sms_data.update({"send_start_time": sending_start_time})
                    sending_end_time = datetime.now()
                    # attempt_start_time = time.time()
                    response_lines = []
                    sms_sent = False
                    # Wait for a definitive response (+CMGS, ERROR, +CME ERROR, or +CMS ERROR)
                    response_timeout = 600 # Wait up to 600 seconds for response
                    response_start_time = time.time()                
                    
                    while time.time() - response_start_time < response_timeout:
                        if self.lte.ser.in_waiting > 0:
                            line = self.lte.ser.readline().decode(errors='ignore').strip()
                            if line:
                                response_lines.append(line)

                                logger.info(f"Received line: {line} (attempt {attempts}, test {test_iter + 1}/{sms_test_times})")
                                if "ERROR" in line:
                                    logger.error(f"SMS sending with error: {line}")
                                    sms_data.update({'test_info': f'SMS send error: {line}'})
                                    break
                                if "+CMGS" in line and not sms_sent:
                                    sending_end_time = datetime.now()
                                    sms_data.update({
                                        "send_end_time": sending_end_time,
                                        "result": "success"
                                    })
                                    logger.info(f"SMS sent successfully at time: {sending_end_time} (attempt {attempts})")
                                    sms_data.update({'test_info': f"SMS sent successfully at time: {sending_end_time} (attempt {attempts})"})
                                    sms_sent = True
                                    success = True  # Consider sending successful
                                    break
                                # if "+CMTI" in line:
                                #     if line not in pending_sms:  # Avoid duplicate notifications
                                #         pending_sms.append(line)  # Store +CMTI for processing
                                #         logger.log_test_result(f"Added to pending SMS: {line}")
                        time.sleep(0.1)
                        # Process pending SMS notifications
                        # if pending_sms:
                        #     for sms_line in pending_sms[:]:  # Iterate over a copy to allow removal
                        #         receiving_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                        #         logger.log_test_result(f"Processing SMS at time: {receiving_time} (attempt {attempts})")
                        #         result = read_sms(sms_line, message, own_number)
                        #         if result:
                        #             if result.get('self_verified') == "success":
                        #                 sms_data.update({
                        #                     "Send result": "success",
                        #                     "Sending end": sending_end_time,
                        #                     "Receiving time": receiving_time,
                        #                     'Receiving number': result['send_to'],
                        #                     'SCTS time': result['timestamp'],
                        #                     'Message received': result['message'],
                        #                     'Self SMS Verified': result.get('self_verified', 'fail'),
                        #                     "Receive result": "success",
                        #                     'Test info': f'Self-SMS test completed after {attempts} attempt(s)'
                        #                 })
                        #                 pending_sms.remove(sms_line)  # Remove processed SMS
                        #                 success = True
                        #                 sms_sent= True
                        #             else:
                        #                 if result.get('send_to') != own_number:
                        #                     pending_sms.remove(sms_line)  # Remove if not from expected number
                        #                 else:
                        #                     # Handle previous SMS
                        #                     if result["message"]:
                        #                         try:
                        #                             received_sms_id = int(result["message"].split(':')[-1])
                        #                             update_data = {
                        #                                 "Receiving time": receiving_time,
                        #                                 "Receiving number": result["send_to"],
                        #                                 "SCTS time": result["timestamp"],
                        #                                 "Message received": result["message"],
                        #                                 "Receive result": "success",
                        #                                 "Self SMS Verified": "success",
                        #                                 "Test info": f"Self-SMS verified for previous test ID {received_sms_id} after {attempts} attempt(s)"
                        #                             }
                        #                             if handler.update_buffer_data("sms", result["message"], update_data):
                        #                                 logger.log_test_result(f"Updated buffer for previous SMS: {result['message']}")
                        #                             else:
                        #                                 logger.log_test_result("No matching SMS record found in buffer")
                        #                         except (ValueError, IndexError):
                        #                             logger.log_test_result(f"Could not extract SMS ID from message: {result['message']}")
                        #                         pending_sms.remove(sms_line)  # Remove processed SMS
                        #         else:
                        #             sms_data.update({'Test info': f'Failed to read received SMS after {attempts} attempt(s)'})
                        #             pending_sms.remove(sms_line)  # Remove failed SMS to avoid re-processing
                        #     if success:
                        #         break
                        #     time.sleep(0.1)
                    
                    if not sms_sent:
                        logger.error(f"Sending attempt {attempts} failed, retrying")
                        # Calculate sleep time: 1s after 1st failure, 3s after 2nd, 5s after 3rd, etc.
                        sleep_time = (attempts * 10)  # 1, 3, 5, 7, ...
                        # Ensure total sleep time doesn't push us beyond max_window
                        if cumulative_sleep_time + sleep_time + (time.time() - test_start_time) < max_window:
                            logger.info(f"Sleeping for {sleep_time}s before retry attempt {attempts + 1}")
                            time.sleep(sleep_time)
                            cumulative_sleep_time += sleep_time
                        else:
                            logger.error(f"Skipping sleep; cumulative sleep time ({cumulative_sleep_time + sleep_time}s) would exceed max window")
                            break
                    else:
                        logger.info(f"SMS sending with test ID {SMS_ID} succeeded after {attempts} attempt(s)")
                        break
                    
                except Exception as e:
                    logger.error(f"SMS sending attempt {attempts} for SMS test ID {SMS_ID} failed with exception: {str(e)}")
                    sms_data.update({'test_info': f'Exception after {attempts} attempt(s): {str(e)}'})
                    if attempts >= max_attempts:
                        logger.error(f"SMS test ID {SMS_ID} failed after {attempts} attempts: maximum attempts reached")

            # if not success:
            #     if attempts >= max_attempts:
            #         sms_data.update({'Test info': f'Failed after {attempts} attempts: maximum attempts reached'})
            #     else:
            #         sms_data.update({'Test info': f'Failed after {attempts} attempt(s) within {max_window}s'})
            #     logger.log_test_result(f"SMS test ID {SMS_ID} failed after {attempts} attempt(s)")
            
            sms_record = SMSTest(device_id=self.device_id,**sms_data)
            session.add(sms_record)
            session.commit()
            sms_data_list.append(sms_data)

            logger.info(f"SMS test completed, clearing sms_test_active flag (test {test_iter + 1}/{sms_test_times})")

            if not self.lte.at_health(max_tries=10):
                logger.error(f"AT health check failure after test {test_iter + 1}/{sms_test_times}, stopping further tests")
                logger.error("Sleep 1 min for AT port coming back!")
                time.sleep(60)
            
            SMS_ID += 1  # Increment only after completing the test (success or timeout)
        
        return sms_data_list
        

    def gps_retrieve(self, test_id: int = None) -> Dict:
        response = self.lte.send_at_command("AT+CGPSINFO", delay=2)
        if response is None:
            logger.error("No response from modem")
            return {}
        gps_data = self._parse_gps_response(response, test_id)
        if gps_data:
            self._save_gps_to_db(gps_data)
            logger.info(f"Saved GPS data: {gps_data}")
        else:
            logger.error(f"No valid GPS fix. Response: {response}")
        return gps_data
    

    def gps_retrieve(self, test_id: int = None, max_attempts: int = 10, retry_delay: float = 1.0, fallback_to_zero: bool = True) -> dict:
        """
        Run AT+CGPSINFO up to max_attempts. Skip if response is '+CGPSINFO: ,,,,,,,'
        Return parsed GPS data or fallback (0.0, 0.0).
        """
        gps_data = None

        for attempt in range(1, max_attempts + 1):
            response = self.lte.send_at_command("AT+CGPSINFO", delay=2)
            if not response:
                logger.error(f"Attempt {attempt}/{max_attempts}: no response from modem")
                time.sleep(retry_delay)
                continue

            # Extract the line starting with +CGPSINFO
            cgps_line = None
            for line in response.splitlines():
                if line.strip().startswith("+CGPSINFO"):
                    cgps_line = line.strip()
                    break

            if not cgps_line:
                logger.error(f"Attempt {attempt}/{max_attempts}: no +CGPSINFO line")
                time.sleep(retry_delay)
                continue

            # 🔹 Skip if it's the "no fix" pattern (+CGPSINFO: ,,,,,,,)
            if cgps_line.strip() == "+CGPSINFO: ,,,,,,,":
                logger.info(f"Attempt {attempt}/{max_attempts}: no GPS fix yet")
                time.sleep(retry_delay)
                continue

            # Otherwise, assume valid → parse
            gps_data = self._parse_gps_response(cgps_line, test_id)
            if gps_data:
                try:
                    self._save_gps_to_db(gps_data)
                    logger.info(f"Saved GPS data: {gps_data}")
                except Exception as e:
                    logger.error(f"Error saving GPS data: {e}")
                return gps_data

            # If parsing failed, retry
            logger.error(f"Attempt {attempt}/{max_attempts}: failed to parse line='{cgps_line}'")
            time.sleep(retry_delay)

        # 🔹 After all attempts failed
        logger.error(f"No GPS fix after {max_attempts} attempts")
        if fallback_to_zero:
            gps_data = {
                "test_id": test_id,
                "timestamp": datetime.now(),
                "latitude": "0.0,N",
                "longitude": "0.0,E",
                "latitude_decimal": 0.0,
                "longitude_decimal": 0.0,
            }
            try:
                self._save_gps_to_db(gps_data)
                logger.info("Saved fallback GPS (0.0,0.0)")
            except Exception as e:
                logger.error(f"Error saving fallback GPS: {e}")
            return gps_data

        return gps_data


    # -----------------------------
    # 🔹 Helper functions
    # -----------------------------
    def _parse_gps_response(self, response: str, test_id: int = None) -> dict | None:
        """Parse AT+CGPSINFO response and return gps_data dict or None."""
        if "+CGPSINFO" not in response:
            return None

        try:
            parts = response.split(":")[1].strip().split(",")
            if len(parts) < 4 or not parts[0].strip() or not parts[2].strip():
                return None  # No valid fix

            latitude = f"{parts[0]},{parts[1]}"
            longitude = f"{parts[2]},{parts[3]}"

            return {
                "test_id": test_id,
                "timestamp": datetime.now(),
                "latitude": latitude,
                "longitude": longitude,
                "latitude_decimal": self._convert_to_decimal(latitude, True),
                "longitude_decimal": self._convert_to_decimal(longitude, False),
            }
        except Exception as e:
            logger.error(f"Error parsing GPS response: {e}")
            return None

    def _convert_to_decimal(self, coord: str, is_latitude=True) -> float | None:
        """Convert NMEA format to decimal degrees."""
        try:
            value, direction = coord.split(",")
            degrees = int(value[:2]) if is_latitude else int(value[:3])
            minutes = float(value[2:])
            decimal = degrees + (minutes / 60)
            if direction in ["S", "W"]:
                decimal *= -1
            return round(decimal, 6)
        except Exception:
            return None

    def _save_gps_to_db(self, gps_data: dict) -> None:
        """Save parsed GPS data into DB."""
        session = SessionLocal()
        try:
            gps_record = GPSData(device_id=self.device_id, **gps_data)
            session.add(gps_record)
            session.commit()
        except Exception as e:
            logger.error(f"DB error while saving GPS data: {e}")
            session.rollback()
        finally:
            session.close()
