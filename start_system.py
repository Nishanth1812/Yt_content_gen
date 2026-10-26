import subprocess
import sys
import time
import os
import signal

def signal_handler(sig, frame):
    print("\nShutting down PlotFlicks system...")
    sys.exit(0)

def main():
    signal.signal(signal.SIGINT, signal_handler)
    
    root_dir = os.path.dirname(os.path.abspath(__file__))
    
    print("🎬 Starting PlotFlicks System...")
    print("--------------------------------")
    
    print("🔹 Launching Backend API (Port 5000)...")
    backend_env = os.environ.copy()
    backend_env["PYTHONPATH"] = root_dir
    backend = subprocess.Popen(
        [sys.executable, "backend/app.py"],
        cwd=root_dir,
        env=backend_env,
        shell=False
    )

    print("--------------------------------")
    print("✅ Backend is running!")
    print("   API: http://localhost:5000")
    print("--------------------------------")
    print("Press Ctrl+C to stop the backend")
    
    try:
        while True:
            time.sleep(1)
            if backend.poll() is not None:
                print("❌ Backend process ended unexpectedly")
                break
    except KeyboardInterrupt:
        pass
    finally:
        print("\nStopping backend...")
        backend.terminate()
        backend.wait()
        print("Goodbye! 👋")

if __name__ == "__main__":
    main()
