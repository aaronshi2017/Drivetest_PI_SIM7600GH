# Drive Test Web Server — Raspberry Pi + SIM7600

A **FastAPI-based web server** running on a Raspberry Pi with a SIM7600 LTE modem, designed for mobile network drive testing. It collects LTE signal metrics and GPS location data, stores results in a local SQLite database, and presents a real-time web dashboard with live log streaming over WebSocket.

---

## Features

- LTE signal testing via AT commands over serial (SIM7600)
- GPS location tracking correlated with signal measurements
- Real-time log streaming to browser via WebSocket (`/ws/logs`)
- SQLite database with Alembic migrations for schema management
- Multiple dashboard UI versions (`/`, `/v2`, `/v3`)
- Device-ID-based configuration for multi-unit deployments
- SMS, ping, and RF band test support
- Configurable APN, PLMN, band lock, and test repetition counts

---

## Hardware Requirements

| Component | Details |
|-----------|---------|
| SBC | Raspberry Pi (any model with USB) |
| LTE Modem | SIM7600 (tested on SIM7600G-H) |
| SIM Card | LTE-capable SIM (e.g. Rogers, Telus, Bell) |
| Connection | USB to Raspberry Pi |

---

## Software Requirements

- Python 3.9+
- FastAPI
- Uvicorn
- SQLAlchemy
- Alembic
- pyserial
- Jinja2

Install all dependencies:

```bash
pip install fastapi uvicorn sqlalchemy alembic pyserial jinja2
```

---

## Project Structure

```
fast_web_server/
├── main.py                        # FastAPI app entry point
├── alembic.ini                    # Alembic configuration
├── alembic/                       # Database migration scripts
├── testlteserial.py               # Standalone serial port test utility
└── app/
    ├── modules/
    │   ├── lte_module.py          # AT command interface for SIM7600
    │   └── database.py            # ORM models & DatabaseManager
    ├── routes/
    │   └── testAPI.py             # REST API routes (/api/...)
    ├── services/
    │   └── test_service.py        # Test orchestration (RF, SMS, Ping, GPS)
    ├── utils/
    │   ├── websocket_manager.py   # WebSocket connection management
    │   ├── config_loader.py       # Device config & ID loader
    │   └── logger.py              # Application logger
    ├── static/                    # CSS, JS, map assets
    └── templates/                 # Jinja2 HTML templates
        ├── index.html             # Dashboard v1
        ├── index v2.html          # Dashboard v2
        └── index v3.html          # Dashboard v3
```

---

## How a Test is Performed

Each test run follows this sequence, orchestrated by `TestService` in `test_service.py`. One full cycle represents a single **location stop** during the drive.

```
Start Test Stop
    │
    ├─── 1. GPS Retrieval  (AT+CGPSINFO)
    │         Polls the modem for a GPS fix, up to 10 attempts with 1s delay.
    │         Skips responses where all fields are empty (no satellite lock).
    │         Converts raw NMEA coordinates to decimal degrees.
    │         Falls back to (0.0, 0.0) if no fix obtained after all attempts.
    │         Saves location to → gps_data table
    │
    ├─── 2. RF Scan  (AT+CPSI?)  ×  rf_times
    │         Queries serving cell info from the modem each iteration.
    │         Parses the +CPSI response into structured fields (see RF fields below).
    │         Validates that the reported EARFCN is in the configured allowed list.
    │         If EARFCN doesn't match → marks result as 'fail' (Non-STM PLMN).
    │         If modem reports NO SERVICE → marks result as 'fail'.
    │         Saves each individual scan to → rf_test table
    │
    ├─── 3. SMS Test  (AT+CMGS)  ×  sms_test_times
    │         Clears all stored SMS first (AT+CMGD=1,4).
    │         Sends SMS with unique message ID: "<sms_message>:<SMS_ID>"
    │         Waits up to 600s for +CMGS confirmation from modem.
    │         Retries up to 10 times if sending fails, with escalating delays
    │             (10s after 1st failure, 20s after 2nd, 30s after 3rd, etc.)
    │         Stops retrying if total elapsed time exceeds 300s window.
    │         Records send_start_time on first attempt, send_end_time on +CMGS.
    │         Latency = send_end_time − send_start_time
    │         Saves each SMS result to → sms_test table
    │
    └─── 4. Ping Test  (system ping via usb0)  ×  ping_times
              Runs: ping -I usb0 -s <ping_size> -c <ping_count> <PING_DESTINATION>
              Falls back to www.google.com if 8.8.8.8 fails.
              Parses summary line: packets transmitted, received, loss %, time.
              Parses RTT line: min / avg / max / mdev (jitter).
              Marks result as 'success' if packet loss < 100%.
              Saves each ping run to → ping_test table

Aggregated summary (avg RSRP/RSRQ/SNR, success rates, avg latencies)
saved to → test_results table, linked to session via session_id.
```

---

## Database Schema

The SQLite database (`gps_data.db`) contains 6 tables with the following relationships:

```
test_sessions (1)
    └──── test_results (many)
               ├──── rf_test     (many)
               ├──── sms_test    (many)
               ├──── ping_test   (many)
               └──── gps_data    (many)
```

---

### `test_sessions` — One record per drive test session

| Column | Type | Description |
|--------|------|-------------|
| `id` | String (PK) | Unique session identifier |
| `start_time` | DateTime | Session start time |
| `end_time` | DateTime | Session end time |
| `description` | String | User-provided session description |
| `device_id` | String | Identifier of the test unit |

---

### `test_results` — One record per test location stop

| Column | Type | Description |
|--------|------|-------------|
| `test_id` | Integer (PK) | Auto-incremented test ID |
| `session_id` | String (FK) | Links to `test_sessions` |
| `timestamp` | DateTime | Time of the test |
| `device_id` | String | Test unit identifier |
| `latitude_decimal` | Float | GPS latitude (decimal degrees) |
| `longitude_decimal` | Float | GPS longitude (decimal degrees) |
| `rfscan_success_rate` | Float | % of RF scans that passed |
| `rf_avg_rsrp` | Float | Average RSRP across scans (dBm) |
| `rf_avg_rsrq` | Float | Average RSRQ across scans (dB) |
| `rf_avg_snr` | Float | Average SNR across scans (dB) |
| `sms_success_rate` | Float | % of SMS tests that passed |
| `sms_avg_latency` | Float | Average SMS send latency (ms) |
| `ping_success_rate` | Float | % of ping runs with no packet loss |
| `ping_latency` | Float | Average ping RTT (ms) |

---

### `rf_test` — One record per individual RF scan

| Column | Type | Description |
|--------|------|-------------|
| `rf_test_id` | Integer (PK) | Auto-incremented |
| `test_id` | Integer (FK) | Links to `test_results` |
| `timestamp` | DateTime | Time of the scan |
| `device_id` | String | Test unit identifier |
| `system_mode` | String | e.g. `LTE`, `No Network Service`, `Non-STM PLMN` |
| `operation_mode` | String | e.g. `Online`, `Low Power` |
| `mcc_mnc` | String | Mobile Country/Network Code (e.g. `302720`) |
| `tac` | String | Tracking Area Code (converted from hex to decimal) |
| `scellid` | String | Serving Cell ID |
| `pcellid` | String | Physical Cell ID |
| `frequency_band` | String | LTE band (e.g. `LTE BAND 4`) |
| `earfcn` | String | E-UTRA Absolute Radio Frequency Channel Number |
| `dl_bandwidth_mhz` | String | Downlink bandwidth: 1.4 / 3 / 5 / 10 / 15 / 20 MHz |
| `ul_bandwidth_mhz` | String | Uplink bandwidth in MHz |
| `rsrq_db` | String | Reference Signal Received Quality (dB) |
| `rsrp_dbm` | String | Reference Signal Received Power (dBm) |
| `rssi_dbm` | String | Received Signal Strength Indicator (dBm) |
| `rssnr_db` | String | RS Signal-to-Noise Ratio (dB) |
| `result` | String | `success` or `fail` |

> RF signal quality reference: RSRP > −80 dBm = excellent, −80 to −90 = good, −90 to −100 = fair, < −110 = poor.

---

### `sms_test` — One record per SMS send attempt

| Column | Type | Description |
|--------|------|-------------|
| `sms_test_id` | Integer (PK) | Auto-incremented |
| `test_id` | Integer (FK) | Links to `test_results` |
| `timestamp` | DateTime | Time of the test |
| `device_id` | String | Test unit identifier |
| `send_start_time` | DateTime | Time SMS send was first attempted |
| `send_end_time` | DateTime | Time `+CMGS` confirmation was received |
| `result` | String | `success` or `fail` |
| `test_info` | String | Detail message (e.g. attempt count, error reason) |

> SMS latency = `send_end_time` − `send_start_time`. Includes all retry attempts.

---

### `ping_test` — One record per ping run

| Column | Type | Description |
|--------|------|-------------|
| `ping_test_id` | Integer (PK) | Auto-incremented |
| `test_id` | Integer (FK) | Links to `test_results` |
| `timestamp` | DateTime | Time of the test |
| `device_id` | String | Test unit identifier |
| `packets_transmitted` | String | Number of packets sent |
| `packets_received` | String | Number of packets received |
| `packet_loss_percent` | String | % packet loss |
| `time_ms` | String | Total ping duration (ms) |
| `rtt_min_ms` | String | Minimum round-trip time (ms) |
| `rtt_avg_ms` | String | Average round-trip time (ms) |
| `rtt_max_ms` | String | Maximum round-trip time (ms) |
| `rtt_mdev_ms` | String | RTT mean deviation (ms) — jitter indicator |
| `result` | String | `success` or `fail` |

---

### `gps_data` — GPS fix records

| Column | Type | Description |
|--------|------|-------------|
| `id` | Integer (PK) | Auto-incremented |
| `test_id` | Integer (FK) | Links to `test_results` |
| `device_id` | String | Test unit identifier |
| `latitude` | String | Raw NMEA format (e.g. `4341.12345,N`) |
| `longitude` | String | Raw NMEA format (e.g. `07933.12345,W`) |
| `latitude_decimal` | Float | Decimal degrees (e.g. `43.685417`) |
| `longitude_decimal` | Float | Decimal degrees (e.g. `-79.552083`) |
| `timestamp` | DateTime | Time of GPS fix |

---

## Configuration

The server loads a per-device config file identified by `device_id`. Example:

```json
{
  "LTE_B2_AT_Command": "AT+CNBP=0x40000000,...",
  "LTE_AllBand_AT_Command": "AT+CNBP=0x100200000EE80380,...",
  "PING_DESTINATION": "8.8.8.8",
  "apn": "ltemobile.apn",
  "rf_times": 3,
  "sms_times": 5,
  "ping_times": 4,
  "ping_count": 10,
  "ping_size": 64,
  "ping_timeout": 30,
  "sms_number": "+14161234567",
  "sms_message": "drivetest",
  "earfcn": [1300, 2175],
  "device_id": "your_device_id",
  "plmn": "302720"
}
```

| Parameter | Description |
|-----------|-------------|
| `LTE_B2_AT_Command` | AT command to lock modem to a specific LTE band |
| `LTE_AllBand_AT_Command` | AT command to re-enable all LTE bands |
| `PING_DESTINATION` | Primary ping target IP/host |
| `apn` | APN for data connectivity |
| `rf_times` | RF scan repetitions per test stop |
| `sms_times` | SMS test repetitions per test stop |
| `ping_times` | Ping run repetitions per test stop |
| `ping_count` | Packets per individual ping run |
| `ping_size` | Ping packet size in bytes |
| `ping_timeout` | Ping command timeout (seconds) |
| `sms_number` | Destination number for SMS test |
| `sms_message` | SMS message prefix (unique ID appended automatically) |
| `earfcn` | Allowed EARFCN list — RF test fails if modem reports a different value |
| `device_id` | Unique identifier for this test unit |
| `plmn` | Target PLMN code (e.g. `302720` = Rogers Canada) |

---

## Running the Server

```bash
cd ~/fast_web_server
python main.py
```

Server starts on `http://0.0.0.0:8080`. Access the dashboard at `http://<pi-ip>:8080`.

### Database migration (first run)

Alembic migrations run automatically on startup. To run manually:

```bash
alembic upgrade head
```

---

## API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/` | Main dashboard (v1) |
| `GET` | `/v2` | Dashboard v2 |
| `GET` | `/v3` | Dashboard v3 |
| `GET/POST` | `/api/...` | LTE test API routes |
| `WS` | `/ws/logs` | WebSocket live log stream |

---

## Serial Port Test Utility

Use `testlteserial.py` to verify the SIM7600 serial connection before starting the full server:

```bash
python testlteserial.py
```

---

## Troubleshooting

### Serial port not found
```bash
ls /dev/ttyUSB*
sudo usermod -aG dialout $USER  # then log out and back in
```

### No GPS fix
The modem returns `+CGPSINFO: ,,,,,,,` when there is no satellite lock. The system retries up to 10 times. Ensure the Pi has a clear view of the sky and the SIM7600 GPS antenna is connected. If the vehicle is indoors, GPS will fall back to (0.0, 0.0).

### SMS test keeps failing
Check that `sms_number` is correct and the SIM has SMS capability. The test waits up to 600s per attempt for `+CMGS` confirmation, with up to 10 retries and a 300s total window per test iteration.

### Database issues
```bash
rm gps_data.db
alembic upgrade head
```

---

## Notes

- `gps_data.db` is excluded from the repository via `.gitignore` — it is generated locally on first run
- The server is designed for single-user local network use, not public internet exposure
- Multiple dashboard versions (`/v2`, `/v3`) represent UI iterations during development

---

## License

MIT License — free to use, modify, and distribute.
