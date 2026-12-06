import os
from dotenv import load_dotenv

load_dotenv()

class Config:
    GENAI_API_KEY= os.getenv('GENAI_API_KEY')
    DATABASE_URL = os.getenv('DATABASE_URL')
    LOG_LEVEL = os.getenv('LOG_LEVEL')
    LOG_TO_FILE: bool = os.getenv("LOG_TO_FILE")
    ANALYSIS_PERIOD = os.getenv('ANALYSIS_PERIOD')
    MAX_RETRIES_CODE = int(os.getenv('MAX_RETRIES', 3))  
    API_CALL_DELAY = os.getenv('API_CALL_DELAY')
    PUNTO = str(os.getenv('PUNTO', 24))
    SAVE_TABLE_ID = os.getenv('SAVE_TABLE_ID')
    MAX_RETRIES_FLOW = int(os.getenv('MAX_RETRIES', 3))  
    
config = Config()
