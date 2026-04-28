# app/routes/testAPI.py
import traceback
from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Request
from typing import Dict
from sqlalchemy.orm import Session
from app.modules.database import SMSTest, get_db, TestSession, TestResult, SessionLocal, GPSData, PingTest, RFTest
from app.services.test_service import TestService
from sqlalchemy import desc
from uuid import uuid4
from datetime import datetime
from app.utils.config_loader import load_config_file, save_config, CONFIG_FILE, device_id, session_test_loops
from app.utils.logger import logger, WebSocketLogHandler
from app.modules.lte_module import LTEModule
import asyncio
import random
import pandas as pd
from io import BytesIO
from fastapi.responses import Response


router = APIRouter()

# Config endpoints
@router.get("/load_config")
async def load_config():
    return load_config_file(device_id, CONFIG_FILE)

@router.post("/save_config")
async def save_config_endpoint(config: Dict):
    try:
        if save_config(config, CONFIG_FILE):
            return {"status": "success"}
        raise HTTPException(status_code=500, detail="Error saving config")
    except Exception as e:
        logger.error(f"Failed to save config: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to save config: {str(e)}")

@router.post("/initialize_lte")
async def initialize_lte(data: Dict,request: Request):
    try:
        # Initialize LTEModule with the received config
        use_pi_number = data.get("use_pi_number", False)
        config = data.get("config", {})
        logger.info(f"Initializing LTEModule with config: {config}")
        lte_module = LTEModule(config)
        request.app.state.lte_initialized = lte_module.initialize_module(config)
        # request.app.state.pi_number_sms = use_pi_number
        if not request.app.state.lte_initialized:
            raise RuntimeError("LTE module initialization failed, please verify the logs!")
        logger.info("LTE module initialized successfully with provided config")
        pi_number=lte_module.self_num_update()
        if use_pi_number and pi_number: 
            config["sms_number"]=pi_number
            config["PI_number"]=pi_number
            save_config(config, CONFIG_FILE)
            logger.info("Have updated SMS number to use Pi's number and saved it to json file!")
        return {"status": "success", "message": "LTE module initialized","sms_number":pi_number}
    except Exception as e:
        logger.error(f"Failed to initialize LTE module: {str(e)}\n{traceback.format_exc()}")
        raise HTTPException(status_code=500, detail=f"Failed to initialize LTE module: {str(e)}")

async def run_test_loop(session_id: str, config: Dict, request: Request):
    logger.info(f"Starting test loop for session {session_id}")
    session_test_loops[session_id] = True
    current_lat = 40.7128
    current_lon = -74.0060
    try:
        logger.debug("Initializing TestService")
        test_service = TestService(config)
        logger.debug("TestService initialized")
        if not request.app.state.lte_initialized:
            logger.error("LTE module not initialized")
            return
        while session_test_loops.get(session_id, False):
            db_Test = SessionLocal()
            try:
                test_result = TestResult(
                    session_id=session_id,
                    device_id=device_id,
                    timestamp=datetime.now()
                )
                db_Test.add(test_result)
                db_Test.commit()
                db_Test.refresh(test_result)
                test_id = test_result.test_id

                # Flush logs after each test iteration
                ws_handler = next((h for h in logger.event_logger.handlers if isinstance(h, WebSocketLogHandler)), None)
                if ws_handler:
                    await ws_handler.flush_buffer()

                # 🛑 Check stop flag before heavy work
                if not session_test_loops.get(session_id, False):
                    break

                # Execute GPS test to get coordinates
                if config.get("use_random_gps", False):
                    offset = random.uniform(-0.4, 0.4)
                    current_lat += offset
                    current_lon += offset
                    current_lat = max(-90, min(90, current_lat))
                    current_lon = max(-180, min(180, current_lon))
                    test_result.latitude_decimal = current_lat
                    test_result.longitude_decimal = current_lon
                else:
                    gps_data = test_service.gps_retrieve(test_id)
                    if gps_data.get("latitude_decimal") and gps_data.get("longitude_decimal"):
                        test_result.latitude_decimal = gps_data["latitude_decimal"]
                        test_result.longitude_decimal = gps_data["longitude_decimal"]

                # 🛑 Check stop flag before SMS test
                if not session_test_loops.get(session_id, False):
                    break

                # Execute SMS test
                if config.get("test_sms", False):
                    sms_times = config.get("sms_times", 5)
                    sms_results = test_service.run_sms_test(test_id, sms_times)

                    # Success rate
                    total = len(sms_results)
                    successes = sum(1 for r in sms_results if r.get("result") == "success")
                    test_result.sms_success_rate = (successes / total *100) if total > 0 else 0.0

                    # Latency (in seconds)
                    latencies = []
                    for r in sms_results:
                        start = r.get("send_start_time")
                        end = r.get("send_end_time")
                        if isinstance(start, datetime) and isinstance(end, datetime):
                            latencies.append((end - start).total_seconds())

                    test_result.sms_avg_latency = sum(latencies) / len(latencies) if latencies else 0.0

                # 🛑 Check stop flag before Ping
                if not session_test_loops.get(session_id, False):
                    break

                # Execute Ping test
                if config.get("test_ping", False):
                    ping_times = config.get("ping_times", 40)
                    ping_results = test_service.run_ping_test(test_id, ping_times)

                    # Success rate
                    total = len(ping_results)
                    successes = sum(1 for r in ping_results if r.get("result") == "success")
                    test_result.ping_success_rate = (successes / total *100) if total > 0 else 0.0
                    avg_latencies = []

                    for r in ping_results:
                        try:
                            # Collect average RTT if valid
                            if r.get("rtt_avg_ms") not in [None, "N/A", ""]:
                                avg_latencies.append(float(r["rtt_avg_ms"]))
                        except Exception:
                            continue

                    # Store aggregated results
                    test_result.ping_latency = sum(avg_latencies) / len(avg_latencies) if avg_latencies else 0.0


                # 🛑 Check stop flag before RF test
                if not session_test_loops.get(session_id, False):
                    break

                # Execute RF test
                if config.get("test_rf", False):
                    rf_times=config.get("rf_times", 10)
                    rf_results = test_service.run_rf_test(test_id,rf_times)
                    # Calculate averages
                    successes = [1 for r in rf_results if r.get("result") == "success"]
                    total = len(rf_results)
                    test_result.rfscan_success_rate = (sum(successes) / total *100) if total > 0 else 0.0
                    rsrp_dbms = [r.get("rsrp_dbm", 0.0) for r in rf_results if isinstance(r.get("rsrp_dbm"), (int, float))]
                    rsrq_dbs = [r.get("rsrq_db", 0.0) for r in rf_results if isinstance(r.get("rsrq_db"), (int, float))]
                    rssnr_dbs = [r.get("rssnr_db", 0.0) for r in rf_results if isinstance(r.get("rssnr_db"), (int, float))]
                    test_result.rf_avg_rsrp = sum(rsrp_dbms) / len(rsrp_dbms) if rsrp_dbms else 0.0
                    test_result.rf_avg_rsrq = sum(rsrq_dbs) / len(rsrq_dbs) if rsrq_dbs else 0.0
                    test_result.rf_avg_snr = sum(rssnr_dbs) / len(rssnr_dbs) if rssnr_dbs else 0.0


                db_Test.commit()


            finally:
                db_Test.close()

            # ✅ Now put the sleep inside loop
            await asyncio.sleep(5)

    except Exception as e:
        logger.error(f"Test cycle failed for session {session_id}: {str(e)}")
        session_test_loops.pop(session_id, None)
    finally:
        logger.info(f"Test loop for session {session_id} stopped")

        # Broadcast stop event
        from app.utils.websocket_manager import active_connections
        for ws in active_connections:
            await ws.send_text(f"Test loop stopped for session {session_id}")

# -------- Session management --------
@router.post("/start_session")
async def start_session(background_tasks: BackgroundTasks, data: Dict, request: Request, db_Session: Session = Depends(get_db)):
    try:
        description = data.get("description", "No description")
        config = data.get("config", {})
        # Fix 1: check LTE initialized safely
        if not hasattr(request.app.state, "lte_initialized") or not request.app.state.lte_initialized:
            raise HTTPException(status_code=400, detail="LTE module not initialized")
        session_id = f"{uuid4().hex[:8]}_{datetime.now().strftime('%Y%m%d')}"
        session = TestSession(
            id=session_id,
            description=description,
            start_time=datetime.now(),
            device_id=device_id
        )
        db_Session.add(session)
        db_Session.commit()
        db_Session.refresh(session)
        logger.info(f"Created TestSession with ID: {session_id}")

        # Start the test loop as a background task
        background_tasks.add_task(run_test_loop, session_id, config, request)
        logger.info(f"Session {session_id} started with test loop")
        return {"session_id": session_id, "status": "success"}
    except Exception as e:
        logger.error(f"Failed to start session: {str(e)}")
        # Fix 2: Only pop if session_id exists
        if "session_id" in locals():
            session_test_loops.pop(session_id, None)
        raise HTTPException(status_code=500, detail=f"Failed to start session: {str(e)}")

@router.post("/stop_session")
async def stop_session(session_id: str, db_Session: Session = Depends(get_db)):
    try:
        session = db_Session.query(TestSession).filter(TestSession.id == session_id).first()
        if not session:
            raise HTTPException(status_code=404, detail="Session not found")
        session.end_time = datetime.now()
        db_Session.commit()
        # Signal the test loop to stop
        if session_id in session_test_loops:
            session_test_loops[session_id] = False
        logger.info(f"Session {session_id} stopped")
        return {"status": "success"}
    except Exception as e:
        logger.error(f"Failed to stop session: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to stop session: {str(e)}")

# New endpoint to get recent sessions
@router.get("/get_sessions")
async def get_sessions(limit: int = 10, from_date: str = None, to_date: str = None, db: Session = Depends(get_db)):
    try:
        query = db.query(TestSession).order_by(desc(TestSession.end_time))
        
        # Apply date filters if provided
        if from_date:
            try:
                from_date = datetime.strptime(from_date, '%Y-%m-%d')
                query = query.filter(TestSession.end_time >= from_date)
            except ValueError:
                raise HTTPException(status_code=400, detail="Invalid from_date format. Use YYYY-MM-DD.")
        if to_date:
            try:
                to_date = datetime.strptime(to_date, '%Y-%m-%d')
                # Add one day to include sessions ending on to_date
                to_date = to_date.replace(hour=23, minute=59, second=59)
                query = query.filter(TestSession.end_time <= to_date)
            except ValueError:
                raise HTTPException(status_code=400, detail="Invalid to_date format. Use YYYY-MM-DD.")

        sessions = query.limit(limit).all()
        return [
            {
                "id": session.id,
                "start_time": session.start_time.isoformat() if session.start_time else None,
                "end_time": session.end_time.isoformat() if session.end_time else None,
                "description": session.description,
                "device_id": session.device_id
            }
            for session in sessions
        ]
    except Exception as e:
        logger.error(f"Failed to fetch sessions: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to fetch sessions: {str(e)}")

# New endpoint to get map data for a session
@router.get("/get_map_data")
async def get_map_data(session_id: str, db: Session = Depends(get_db)):
    try:
        # Query test results for the given session_id
        results = db.query(TestResult).filter(TestResult.session_id == session_id).all()
        if not results:
            return []
        
        # Format results for the frontend
        map_data = [
            {
                "latitude": result.latitude_decimal,
                "longitude": result.longitude_decimal,
                "timestamp": result.timestamp.isoformat() if result.timestamp else None,
                "rf_success_rate": result.rfscan_success_rate,
                "sms_success_rate": result.sms_success_rate,
                "ping_success_rate": result.ping_success_rate
            }
            for result in results
            if result.latitude_decimal is not None and result.longitude_decimal is not None
            and result.latitude_decimal != 0 and result.longitude_decimal != 0
        ]
        return map_data
    except Exception as e:
        logger.error(f"Failed to fetch map data for session {session_id}: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to fetch map data: {str(e)}")

# New endpoint to flush buffered logs
@router.post("/flush_logs")
async def flush_logs():
    """Flush buffered logs to all connected WebSocket clients."""
    ws_handler = next((h for h in logger.event_logger.handlers if isinstance(h, WebSocketLogHandler)), None)
    if ws_handler:
        await ws_handler.flush_buffer()
        return {"status": "success", "message": "Buffered logs flushed"}
    return {"status": "success", "message": "No WebSocketLogHandler found or no buffered logs to flush"}

@router.get("/generate_report")
async def generate_report(session_id: str, db: Session = Depends(get_db)):
    """
    Generate an Excel report for the selected session with multiple sheets based on test_id.
    """
    try:
        # Fetch session details
        session = db.query(TestSession).filter(TestSession.id == session_id).first()
        if not session:
            raise HTTPException(status_code=404, detail="Session not found")

        # Get all test_ids associated with the session_id from TestResult
        test_results = db.query(TestResult).filter(TestResult.session_id == session_id).all()
        if not test_results:
            raise HTTPException(status_code=404, detail="No test results found for this session")

        test_ids = [result.test_id for result in test_results]

        # Query data from each table using test_ids
        session_data = db.query(TestSession).filter(TestSession.id == session_id).all()
        test_results_data = db.query(TestResult).filter(TestResult.test_id.in_(test_ids)).all()
        sms_tests = db.query(SMSTest).filter(SMSTest.test_id.in_(test_ids)).all() if hasattr(SMSTest, 'test_id') else []
        ping_tests = db.query(PingTest).filter(PingTest.test_id.in_(test_ids)).all() if hasattr(PingTest, 'test_id') else []
        rf_tests = db.query(RFTest).filter(RFTest.test_id.in_(test_ids)).all() if hasattr(RFTest, 'test_id') else []
        gps_data = db.query(GPSData).filter(GPSData.test_id.in_(test_ids)).all() if hasattr(GPSData, 'test_id') else []

        # Convert query results to DataFrames
        def to_dataframe(data, columns):
            if not data:
                return pd.DataFrame(columns=columns)
            return pd.DataFrame([vars(item) for item in data], columns=columns)

        # Define columns for each table based on the updated schema
        session_columns = ["id", "start_time", "end_time", "description", "device_id"]
        test_result_columns = ["test_id", "session_id", "timestamp", "device_id", "latitude_decimal", "longitude_decimal", "rfscan_success_rate", "rf_avg_rsrp", "rf_avg_rsrq", "rf_avg_snr", "sms_success_rate", "sms_avg_latency", "ping_success_rate", "ping_latency"]
        sms_test_columns = ["sms_test_id", "test_id", "timestamp", "device_id", "send_start_time", "send_end_time", "result", "test_info"]
        ping_test_columns = ["ping_test_id", "test_id", "timestamp", "device_id", "packets_transmitted", "packets_received", "packet_loss_percent", "time_ms", "rtt_min_ms", "rtt_avg_ms", "rtt_max_ms", "rtt_mdev_ms", "result"]
        rf_test_columns = ["rf_test_id", "test_id", "timestamp", "device_id", "system_mode", "operation_mode", "mcc_mnc", "tac", "scellid", "pcellid", "frequency_band", "earfcn", "dl_bandwidth_mhz", "ul_bandwidth_mhz", "rsrq_db", "rsrp_dbm", "rssi_dbm", "rssnr_db", "result"]
        gps_data_columns = ["id", "test_id", "device_id", "latitude", "longitude", "latitude_decimal", "longitude_decimal", "timestamp"]

        session_df = to_dataframe(session_data, session_columns)
        test_results_df = to_dataframe(test_results_data, test_result_columns)
        sms_tests_df = to_dataframe(sms_tests, sms_test_columns)
        ping_tests_df = to_dataframe(ping_tests, ping_test_columns)
        rf_tests_df = to_dataframe(rf_tests, rf_test_columns)
        gps_data_df = to_dataframe(gps_data, gps_data_columns)

        # Create an Excel file with multiple sheets
        output = BytesIO()
        with pd.ExcelWriter(output, engine='openpyxl') as writer:
            session_df.to_excel(writer, sheet_name="Session", index=False)
            test_results_df.to_excel(writer, sheet_name="TestResults", index=False)
            if sms_tests_df.empty:
                pd.DataFrame(columns=sms_test_columns).to_excel(writer, sheet_name="SMSTests", index=False)
            else:
                sms_tests_df.to_excel(writer, sheet_name="SMSTests", index=False)
            if ping_tests_df.empty:
                pd.DataFrame(columns=ping_test_columns).to_excel(writer, sheet_name="PingTests", index=False)
            else:
                ping_tests_df.to_excel(writer, sheet_name="PingTests", index=False)
            if rf_tests_df.empty:
                pd.DataFrame(columns=rf_test_columns).to_excel(writer, sheet_name="RFTests", index=False)
            else:
                rf_tests_df.to_excel(writer, sheet_name="RFTests", index=False)
            if gps_data_df.empty:
                pd.DataFrame(columns=gps_data_columns).to_excel(writer, sheet_name="GPSData", index=False)
            else:
                gps_data_df.to_excel(writer, sheet_name="GPSData", index=False)

        output.seek(0)

        # Return the Excel file as a downloadable response
        headers = {
            "Content-Disposition": f"attachment; filename={session_id}_report.xlsx",
            "Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        }
        return Response(content=output.getvalue(), headers=headers, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    except Exception as e:
        logger.error(f"Error generating report for session {session_id}: {str(e)}\n{traceback.format_exc()}")
        raise HTTPException(status_code=500, detail=f"Error generating report: {str(e)}")