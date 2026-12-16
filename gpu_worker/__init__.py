"""Remote GPU engine (optional): the same DTC app run on a Google Cloud GPU server or in a free Colab notebook.

server.py        small key-protected API: /health, /run-job, /progress, /result, /heartbeat (Google Cloud)
colab_worker.py  watches a Google Drive job folder instead of an API (free Colab)
autooff.py       when the engine stops itself (no heartbeat for 10 min, or no job for 30 min; never during a job)
The laptop never needs this folder: with the GPU engine Off the app works exactly as before."""
