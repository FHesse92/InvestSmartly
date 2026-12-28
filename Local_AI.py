"""Talks to the free AI model that runs on this computer (Ollama).

ask(instructions, question, answer_format)   returns the AI's answer as data
start_job(name)                              names the work of the current request
stop_job(name)                               stops it, also inside Ollama

One-time setup:
1. Install Ollama from https://ollama.com/download
2. Open a Command Prompt and run:  ollama pull qwen3:8b
"""
import json
import socket
import threading
from http.client import HTTPConnection, HTTPException

MODEL = "qwen3:8b"  # with 8 GB of memory or less, use "qwen3:4b"
OLLAMA_ADDRESS = ("127.0.0.1", 11434)
CONTEXT_SIZE = 8192  # how much text the AI can take in at once; more needs more memory
TIMEOUT_SECONDS = 600  # a slow computer can need minutes for the first answer

_request = threading.local()  # every request from the GUI runs in its own thread
_lock = threading.Lock()
_connections = {}  # job name -> open connection to Ollama
_stopped = set()  # names of jobs that were stopped


class AIError(Exception):
    """A problem with the AI, in words that can be shown to the user."""


def ask(instructions, question, answer_format, max_words=600):
    """Ask the AI and return its answer in the form given by answer_format."""
    answer = _call("/api/chat", {
        "model": _choose_model(),
        "messages": [
            {"role": "system", "content": instructions},
            {"role": "user", "content": question},
        ],
        "format": answer_format,
        "think": False,
        "stream": False,
        "keep_alive": "30m",  # makes the next answers faster
        "options": {"temperature": 0, "num_predict": int(max_words * 1.5), "num_ctx": CONTEXT_SIZE},
    })
    try:
        return json.loads(answer["message"]["content"])
    except (KeyError, TypeError, ValueError):
        raise AIError("The AI gave an unusable answer. Try again or word it differently.")


def _choose_model():
    """Use MODEL if it is installed, otherwise the first other local model."""
    installed = [m["name"] for m in _call("/api/tags").get("models") or []]
    if MODEL in installed:
        return MODEL
    local = [name for name in installed if not name.endswith("cloud") and "embed" not in name]
    if not local:
        raise AIError("No AI model is installed yet. Open a Command Prompt and run: ollama pull " + MODEL)
    return local[0]


def start_job(name):
    """Name the work of the current request, so that it can be stopped."""
    _request.job = name


def stop_job(name):
    """Stop a job. Ollama stops writing as soon as the connection is closed."""
    with _lock:
        _stopped.add(name)
        connection = _connections.get(name)
    if connection and connection.sock:
        try:
            connection.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass  # it had just finished


def _call(path, content=None):
    job = getattr(_request, "job", "")
    body = json.dumps(content).encode("utf-8") if content else None
    connection = HTTPConnection(*OLLAMA_ADDRESS, timeout=TIMEOUT_SECONDS)
    try:
        connection.connect()
        with _lock:
            if job in _stopped:
                raise AIError("Stopped.")
            if job:
                _connections[job] = connection
        connection.request("POST" if body else "GET", path, body, {"Content-Type": "application/json"})
        response = connection.getresponse()
        answer = json.loads(response.read())
        if response.status != 200:
            raise AIError("Ollama reported: %s" % answer.get("error", "error %d" % response.status))
        return answer
    except (OSError, ValueError, HTTPException) as error:
        if job in _stopped:
            raise AIError("Stopped.")
        if isinstance(error, (TimeoutError, socket.timeout)):
            raise AIError("The AI took too long. Try a smaller model, such as qwen3:4b.")
        raise AIError("Ollama isn't running. Start it from the Start menu, or install it from ollama.com/download")
    finally:
        with _lock:
            _connections.pop(job, None)
        connection.close()
