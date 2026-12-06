import logging
import os
from logging.handlers import TimedRotatingFileHandler
from config import Config
from datetime import datetime
from google.cloud import storage
import atexit
import threading

class GCSHandler(logging.Handler):
    """
    Custom logging handler that uploads log files to Google Cloud Storage
    """
    def __init__(self, bucket_name: str, production_line_id: str, local_log_file: str):
        super().__init__()
        self.bucket_name = bucket_name
        self.production_line_id = production_line_id
        self.local_log_file = local_log_file
        self.storage_client = storage.Client()
        self.bucket = self.storage_client.bucket(bucket_name)
        self.upload_lock = threading.Lock()
        
    def emit(self, record):
        """
        Override emit to do nothing - we'll handle uploads separately
        """
        pass
    
    def upload_to_gcs(self):
        """
        Upload the local log file to GCS
        """
        if not os.path.exists(self.local_log_file):
            return
            
        try:
            with self.upload_lock:
                today = datetime.now().strftime("%Y-%m-%d")
                gcs_path = f"cloud_run_logs/{self.production_line_id}_{today}.log"
                
                blob = self.bucket.blob(gcs_path)
                blob.upload_from_filename(self.local_log_file)
                
        except Exception as e:
            # Use print instead of logging to avoid recursion
            print(f"Failed to upload log to GCS: {e}")


def upload_logs_to_gcs(local_log_file: str, bucket_name: str, production_line_id: str):
    """
    Upload logs to GCS bucket
    """
    try:
        storage_client = storage.Client()
        bucket = storage_client.bucket(bucket_name)
        
        today = datetime.now().strftime("%Y-%m-%d")
        gcs_path = f"cloud_run_logs/{production_line_id}_{today}.log"
        
        blob = bucket.blob(gcs_path)
        blob.upload_from_filename(local_log_file)
        
    except Exception as e:
        print(f"Failed to upload log to GCS: {e}")


def setup_logging(production_line_id: str):
    """
    Set up separate logging for each production line ID with GCS integration
    """
    # Create logs directory if it doesn't exist
    log_dir = 'logs'
    os.makedirs(log_dir, exist_ok=True)
    
    # GCS bucket configuration
    GCS_BUCKET = "bucket_name"
    
    # Create a specific logger for this production line
    logger_name = f"production_line_{production_line_id}"
    prod_logger = logging.getLogger(logger_name)
    log_level = getattr(logging, Config.LOG_LEVEL, logging.INFO)
    prod_logger.setLevel(log_level)
    
    # Clear any existing handlers for this specific logger
    prod_logger.handlers.clear()
    
    # Prevent propagation to root logger to avoid duplicate console messages
    prod_logger.propagate = False
    
    # --- Console handler (with production line ID prefix) ---
    console_log_format = f'[{production_line_id}] %(levelname)s - %(filename)s:%(lineno)d - %(message)s'
    console_formatter = logging.Formatter(console_log_format, datefmt='%Y-%m-%d %H:%M:%S')
    console_handler = logging.StreamHandler()
    console_handler.setLevel(log_level)
    console_handler.setFormatter(console_formatter)
    prod_logger.addHandler(console_handler)
    
     # --- File handler (for local saves) ---
    if getattr(Config, "LOG_TO_FILE", True):
        unified_log_format = '%(asctime)s - %(name)s - %(levelname)s - %(filename)s:%(lineno)d - %(message)s'
        unified_formatter = logging.Formatter(unified_log_format, datefmt='%Y-%m-%d %H:%M:%S')
        today = datetime.now().strftime("%Y-%m-%d")
        log_file = os.path.join(log_dir, f'{production_line_id}_{today}.log')
         
        unified_handler = TimedRotatingFileHandler(
            filename=log_file,
             when='midnight',
             interval=1,
             backupCount=30,  # Keep 30 days of logs
             encoding='utf-8')
    unified_handler.setLevel(logging.INFO)  # Only log INFO and above to file
    unified_handler.setFormatter(unified_formatter)
    unified_handler.suffix = "%Y-%m-%d"
    prod_logger.addHandler(unified_handler)
    
    if not os.path.exists(log_file):
        open(log_file, 'a').close()

    prod_logger.info(f"=== Logging initialized for production line {production_line_id} ===")
    
    # --- GCS Integration ---
    try:
        gcs_handler = GCSHandler(GCS_BUCKET, production_line_id, log_file)
            
            # Upload logs periodically (every 5 minutes)
        def periodic_upload():
            gcs_handler.upload_to_gcs()
            timer = threading.Timer(300.0, periodic_upload)  # 300 seconds = 5 minutes
            timer.daemon = True
            timer.start()
            
        periodic_upload()
            
            # Upload logs on application exit
        def upload_on_exit():
            prod_logger.info(f"=== Uploading final logs for production line {production_line_id} to GCS ===")
            gcs_handler.upload_to_gcs()
            
        atexit.register(upload_on_exit)
            
        prod_logger.info(f"GCS logging enabled - logs will be uploaded to gs://{GCS_BUCKET}")
            
    except Exception as e:
        prod_logger.warning(f"Failed to initialize GCS logging: {e}. Continuing with local logging only.")
    
    return prod_logger
