"""Publish whole progress snapshots to the polling service."""

import json
import os
import time


def publish(folder, value):
    path = folder / 'progress.json'
    temporary = folder / '.progress-next.json'
    text = json.dumps(value)
    try:
        temporary.write_text(text, encoding='utf-8')
        # A Windows reader may briefly prevent replacing a file. Keep the
        # previous complete snapshot if the reader persists.
        for delay in (.005, .010, .020, 0):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if delay:
                    time.sleep(delay)
    finally:
        temporary.unlink(missing_ok=True)
    print(text, flush=True)
