import os
import sys
import threading
from kelong_tts2 import *
import threading
current_dir = os.path.dirname(os.path.abspath(__file__))
sys.path.append(current_dir)

if __name__ == "__main__":


    fastapi_thread = threading.Thread(target=start_service)
    word_thread = threading.Thread(target=start_workers, args=(1,))

    fastapi_thread.start()
    gradio_thread.start()
    word_thread.start()

    fastapi_thread.join()
    word_thread.join()