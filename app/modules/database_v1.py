from sqlalchemy import Column, Integer, Float, String, DateTime, ForeignKey, create_engine
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, Session
from datetime import datetime

engine = create_engine('sqlite:///gps_data.db')
Base = declarative_base()
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

class GPSData(Base):
    __tablename__ = "gps_data"
    id = Column(Integer, primary_key=True, autoincrement=True)
    test_id = Column(Integer, ForeignKey('test_results.test_id'))
    device_id = Column(String)
    latitude = Column(String, nullable=True)
    longitude = Column(String, nullable=True)
    latitude_decimal = Column(Float, nullable=True)
    longitude_decimal = Column(Float, nullable=True)
    timestamp = Column(DateTime, default=datetime.now)

class TestSession(Base):
    __tablename__ = 'test_sessions'
    id = Column(String, primary_key=True)
    start_time = Column(DateTime, default=datetime.now)
    end_time = Column(DateTime, nullable=True)
    description = Column(String)
    device_id = Column(String)

class TestResult(Base):
    __tablename__ = 'test_results'
    test_id = Column(Integer, primary_key=True, autoincrement=True)
    session_id = Column(String, ForeignKey('test_sessions.id'))
    timestamp = Column(DateTime, default=datetime.now)
    device_id = Column(String)
    latitude_decimal = Column(Float, nullable=True)
    longitude_decimal = Column(Float, nullable=True)
    rfscan_success_rate = Column(Float, default=0.0)
    rf_avg_rsrp = Column(Float, default=0.0)
    rf_avg_rsrq = Column(Float, default=0.0)
    rf_avg_snr = Column(Float, default=0.0)
    sms_success_rate = Column(Float, default=0.0)
    sms_avg_latency = Column(Float, default=0.0)
    ping_success_rate = Column(Float, default=0.0)
    ping_latency = Column(Float, default=0.0)

class RFTest(Base):
    __tablename__ = 'rf_test'
    rf_test_id = Column(Integer, primary_key=True, autoincrement=True)
    test_id = Column(Integer, ForeignKey('test_results.test_id'))
    timestamp = Column(DateTime, default=datetime.now)
    device_id = Column(String)
    system_mode = Column(String, default='N/A')
    operation_mode = Column(String, default='N/A')
    mcc_mnc = Column(String, default='N/A')
    tac = Column(String, default='N/A')
    scellid = Column(String, default='N/A')
    pcellid = Column(String, default='N/A')
    frequency_band = Column(String, default='N/A')
    earfcn = Column(String, default='N/A')
    dl_bandwidth_mhz = Column(String, default='N/A')
    ul_bandwidth_mhz = Column(String, default='N/A')
    rsrq_db = Column(String, default='N/A')
    rsrp_dbm = Column(String, default='N/A')
    rssi_dbm = Column(String, default='N/A')
    rssnr_db = Column(String, default='N/A')
    result = Column(String, default='fail')

class SMSTest(Base):
    __tablename__ = 'sms_test'
    sms_test_id = Column(Integer, primary_key=True, autoincrement=True)
    test_id = Column(Integer, ForeignKey('test_results.test_id'))
    timestamp = Column(DateTime, default=datetime.now)
    device_id = Column(String)
    send_start_time = Column(DateTime, default=datetime.now)
    send_end_time = Column(DateTime, default=datetime.now)
    result = Column(String, default='fail')
    test_info = Column(String, default='N/A')

class PingTest(Base):
    __tablename__ = 'ping_test'
    ping_test_id = Column(Integer, primary_key=True, autoincrement=True)
    test_id = Column(Integer, ForeignKey('test_results.test_id'))
    timestamp = Column(DateTime, default=datetime.now)
    device_id = Column(String)
    packets_transmitted = Column(String, default='N/A')
    packets_received = Column(String, default='N/A')
    packet_loss_percent = Column(String, default='N/A')
    time_ms = Column(String, default='N/A')
    rtt_min_ms = Column(String, default='N/A')
    rtt_avg_ms = Column(String, default='N/A')
    rtt_max_ms = Column(String, default='N/A')
    rtt_mdev_ms = Column(String, default='N/A')
    result = Column(String, default='fail')

class DatabaseManager:
    def __init__(self, device_id, db_file='gps_data.db'):
        self.device_id = device_id
        self.db_file = db_file
        self.engine = create_engine(f'sqlite:///{db_file}')
        Base.metadata.create_all(bind=self.engine)

    def initialize(self):
        """Initialize the database schema."""
        Base.metadata.create_all(bind=self.engine)

    def get_db(self):
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    def close(self):
        SessionLocal.close_all()  # Close all sessions

# Create tables if not exists (run once or on startup)
Base.metadata.create_all(bind=engine)