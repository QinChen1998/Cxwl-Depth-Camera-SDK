"""Single replaceable snapshot, not a FIFO of acquisition samples."""
import threading

class LatestValue:
    def __init__(self):
        self._lock = threading.Lock()
        self._value = None

    def publish(self, value):
        with self._lock:
            self._value = value

    def take(self):
        with self._lock:
            value, self._value = self._value, None
            return value

    def clear(self):
        self.take()
