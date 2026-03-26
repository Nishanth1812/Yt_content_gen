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
    
    # Start Backend
    print("🔹 Launching Backend API (Port 5000)...")
    backend_env = os.environ.copy()
    backend_env["PYTHONPATH"] = root_dir
    backend = subprocess.Popen(
        [sys.executable, "backend/app.py"],
        cwd=root_dir,
        env=backend_env,
        shell=False
    )
    
    # Start Frontend
    print("🔹 Launching Web UI (Port 3000)...")
    web_ui_dir = os.path.join(root_dir, "web-ui")
    frontend = subprocess.Popen(
        ["npm", "run", "dev"],
        cwd=web_ui_dir,
        shell=True
    )
    
    print("--------------------------------")
    print("✅ System is running!")
    print("   Access the App: http://localhost:3000")
    print("   (Backend API is running internally on port 5000)")
    print("--------------------------------")
    print("Press Ctrl+C to stop all services")
    
    try:
        while True:
            time.sleep(1)
            if backend.poll() is not None:
                print("❌ Backend process ended unexpectedly")
                break
            if frontend.poll() is not None:
                print("❌ Frontend process ended unexpectedly")
                break
    except KeyboardInterrupt:
        pass
    finally:
        print("\nStopping services...")
        backend.terminate()
        # On Windows, shell=True processes are harder to kill cleanly, 
        # but terminating the python script usually propagates nicely or leaves them to be closed by user.
        # For a more robust kill on Windows:
        if sys.platform == 'win32':
            subprocess.call(['taskkill', '/F', '/T', '/PID', str(frontend.pid)])
        else:
            frontend.terminate()
            
        backend.wait()
        print("Goodbye! 👋")

if __name__ == "__main__":
    main()
