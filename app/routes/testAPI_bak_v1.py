from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from typing import Dict
from sqlalchemy.orm import Session
from app.modules.database_v1 import get_db, TestSession, TestResult, RFTest, SMSTest, PingTest, DatabaseManager
from app.services.test_service import TestService, set_lte_module
from uuid import uuid4
from datetime import datetime
from app.utils.config_loader import load_config_file, save_config
from app.utils.logger_bak_3 import logger
from app.modules.lte_module import LTEModule
from main1 import CONFIG_FILE, device_id, app as main_app, session_test_loops
import asyncio

router = APIRouter()

# Config endpoints
@router.get("/load_config")
async def load_config():
    return load_config_file(device_id, CONFIG_FILE)

@router.post("/save_config")
async def save_config_endpoint(config: Dict):
    if save_config(config, CONFIG_FILE):
        return {"status": "success"}
    raise HTTPException(status_code=500, detail="Error saving config")

@router.post("/initialize_lte")
async def initialize_lte(config: Dict):
    try:
        # Initialize LTEModule with the received config
        main_app.state.lte_module = LTEModule(config)
        set_lte_module(main_app.state.lte_module)  # Set the global LTE instance for TestService
        logger.info("LTE module initialized successfully with provided config")
        return {"status": "success", "message": "LTE module initialized"}
    except Exception as e:
        logger.error(f"Failed to initialize LTE module: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to initialize LTE module: {str(e)}")

async def run_test_loop(session_id: str, config: Dict, db: Session):
    """Run a continuous test loop for the session until stopped."""
    logger.info(f"Starting test loop for session {session_id}")
    session_test_loops[session_id] = True
    try:
        test_service = TestService()
        if not main_app.state.lte_module:
            logger.error("LTE module not initialized")
            return

        set_lte_module(main_app.state.lte_module)

        while session_test_loops.get(session_id, False):
            test_result = TestResult(
                session_id=session_id,
                device_id=device_id,
                timestamp=datetime.now()
            )
            db.add(test_result)
            db.commit()
            db.refresh(test_result)
            test_id = test_result.test_id

            # Execute SMS test
            if config.get("test_sms", False):
                for _ in range(config.get("sms_times", 5)):
                    try:
                        sms_result = test_service.run_sms_test(session_id, db)
                        sms_test = SMSTest(
                            test_id=test_id,
                            device_id=device_id,
                            timestamp=datetime.now(),
                            send_result=sms_result.get("send_result", "fail"),
                            sending_end=sms_result.get("sending_end", ""),
                            receiving_time=sms_result.get("receiving_time", ""),
                            receive_result=sms_result.get("receive_result", "fail"),
                            test_info=sms_result.get("test_info", "")
                        )
                        db.add(sms_test)
                        test_result.sms_success_rate = sms_result.get("success_rate", 0.0)
                        test_result.sms_avg_latency = sms_result.get("avg_latency", 0.0)
                    except Exception as e:
                        logger.error(f"SMS test failed: {str(e)}")

            # Execute Ping test
            if config.get("test_ping", False):
                for _ in range(config.get("ping_times", 40)):
                    try:
                        ping_result = test_service.run_ping_test(session_id, db)
                        ping_test = PingTest(
                            test_id=test_id,
                            device_id=device_id,
                            timestamp=datetime.now(),
                            packets_transmitted=ping_result.get("packets_transmitted", "0"),
                            packets_received=ping_result.get("packets_received", "0"),
                            packet_loss_percent=ping_result.get("packet_loss_percent", "0"),
                            time_ms=ping_result.get("time_ms", "0"),
                            rtt_min_ms=ping_result.get("rtt_min_ms", "0"),
                            rtt_avg_ms=ping_result.get("rtt_avg_ms", "0"),
                            rtt_max_ms=ping_result.get("rtt_max_ms", "0"),
                            rtt_mdev_ms=ping_result.get("rtt_mdev_ms", "0"),
                            result=ping_result.get("result", "fail")
                        )
                        db.add(ping_test)
                        test_result.ping_success_rate = ping_result.get("success_rate", 0.0)
                        test_result.ping_latency = ping_result.get("avg_latency", 0.0)
                    except Exception as e:
                        logger.error(f"Ping test failed: {str(e)}")

            # Execute RF test
            if config.get("test_rf", False):
                for _ in range(config.get("rf_times", 10)):
                    try:
                        rf_result = test_service.run_rf_test(session_id, db)
                        rf_test = RFTest(
                            test_id=test_id,
                            device_id=device_id,
                            timestamp=datetime.now(),
                            system_mode=rf_result.get("system_mode", "N/A"),
                            operation_mode=rf_result.get("operation_mode", "N/A"),
                            mcc_mnc=rf_result.get("mcc_mnc", "N/A"),
                            tac=rf_result.get("tac", "N/A"),
                            scellid=rf_result.get("scellid", "N/A"),
                            pcellid=rf_result.get("pcellid", "N/A"),
                            frequency_band=rf_result.get("frequency_band", "N/A"),
                            earfcn=rf_result.get("earfcn", "N/A"),
                            dl_bandwidth_mhz=rf_result.get("dl_bandwidth_mhz", "N/A"),
                            ul_bandwidth_mhz=rf_result.get("ul_bandwidth_mhz", "N/A"),
                            rsrq_db=rf_result.get("rsrq_db", "N/A"),
                            rsrp_dbm=rf_result.get("rsrp_dbm", "N/A"),
                            rssi_dbm=rf_result.get("rssi_dbm", "N/A"),
                            rssnr_db=rf_result.get("rssnr_db", "N/A"),
                            result=rf_result.get("result", "fail")
                        )
                        db.add(rf_test)
                        test_result.rf_avg_rsrp = rf_result.get("rsrp_dbm", 0.0)
                        test_result.rf_avg_rsrq = rf_result.get("rsrq_db", 0.0)
                        test_result.rf_avg_snr = rf_result.get("rssnr_db", 0.0)
                        test_result.rfscan_success_rate = rf_result.get("success_rate", 0.0)
                    except Exception as e:
                        logger.error(f"RF test failed: {str(e)}")

            db.commit()

            # Broadcast test results via WebSocket
            for ws in active_connections:
                await ws.send_text(f"Test cycle completed for session {session_id} at {datetime.now()}")

            # Wait before next iteration
            await asyncio.sleep(5)  # Adjust interval as needed
    except Exception as e:
        logger.error(f"Test loop for session {session_id} failed: {str(e)}")
    finally:
        session_test_loops.pop(session_id, None)
        logger.info(f"Test loop for session {session_id} stopped")

@router.post("/start_session")
async def start_session(background_tasks: BackgroundTasks, data: Dict, db: Session = Depends(get_db)):
    try:
        description = data.get("description", "No description")
        config = data.get("config", {})
        session_id = f"{uuid4().hex[:8]}_{datetime.now().strftime('%Y%m%d')}"
        session = TestSession(
            id=session_id,
            description=description,
            device_id=device_id,
            start_time=datetime.now()
        )
        db.add(session)
        db.commit()
        db.refresh(session)
        logger.info(f"Created TestSession with ID: {session_id}")

        # Start the test loop as a background task
        background_tasks.add_task(run_test_loop, session_id, config, db)
        logger.info(f"Session {session_id} started with test loop")
        return {"session_id": session_id, "status": "success"}
    except Exception as e:
        logger.error(f"Failed to start session: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to start session: {str(e)}")

@router.post("/stop_session")
async def stop_session(session_id: str, db: Session = Depends(get_db)):
    try:
        session = db.query(TestSession).filter(TestSession.id == session_id).first()
        if not session:
            raise HTTPException(status_code=404, detail="Session not found")
        session.end_time = datetime.now()
        db.commit()
        # Signal the test loop to stop
        if session_id in session_test_loops:
            session_test_loops[session_id] = False
        logger.info(f"Session {session_id} stopped")
        return {"status": "success"}
    except Exception as e:
        logger.error(f"Failed to stop session: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to stop session: {str(e)}")

@router.get("/get_sessions")
async def get_sessions(db: Session = Depends(get_db)):
    try:
        sessions = db.query(TestSession).all()
        return [{"id": s.id, "start_time": s.start_time.isoformat(), "description": s.description} for s in sessions]
    except Exception as e:
        logger.error(f"Failed to get sessions: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to get sessions: {str(e)}")

@router.get("/get_map_data")
async def get_map_data(session_id: str, db: Session = Depends(get_db)):
    try:
        results = db.query(TestResult).filter(TestResult.session_id == session_id).all()
        map_data = [
            {
                "latitude": r.latitude_decimal,
                "longitude": r.longitude_decimal,
                "timestamp": r.timestamp.isoformat(),
                "avg_rf": r.rf_avg_rsrp,
                "sms_success_rate": r.sms_success_rate,
                "avg_ping": r.ping_latency
            } for r in results if r.latitude_decimal and r.longitude_decimal
        ]
        return map_data
    except Exception as e:
        logger.error(f"Failed to get map data: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to get map data: {str(e)}")
