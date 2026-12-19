"""Start THOLAN AI:  python run.py     (then open http://127.0.0.1:5000)"""
import os

from tholan import create_app

app = create_app()

if __name__ == "__main__":
    host = os.environ.get("THOLAN_HOST", "127.0.0.1")
    port = int(os.environ.get("THOLAN_PORT", "5000"))
    print(f"THOLAN AI running at http://{host}:{port}   (data in: {app.config['DATA_DIR']})")
    try:
        from waitress import serve
        serve(app, host=host, port=port, threads=8)
    except ImportError:
        print("(waitress not installed - using Flask's development server)")
        app.run(host=host, port=port, threaded=True)
