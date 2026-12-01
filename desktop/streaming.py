"""Incremental SSE parsing; no half frames or unchecked identities reach Qt."""
import json


class Decoder:
    limit = 2 * 1024 * 1024

    def __init__(self, thread=None):
        self.thread, self.identity = thread, None
        self.buffer, self.size, self.frames = b'', 0, []

    def feed(self, chunk):
        self.size += len(chunk)
        if self.size > self.limit:
            raise ValueError('response too large')
        self.buffer = (self.buffer + chunk).replace(b'\r\n', b'\n')
        result = []
        while b'\n\n' in self.buffer:
            raw, self.buffer = self.buffer.split(b'\n\n', 1)
            if not raw.strip():
                continue
            lines = raw.decode('utf-8').splitlines()
            event = next((line[7:] for line in lines if line.startswith('event: ')), None)
            data = json.loads('\n'.join(line[6:] for line in lines if line.startswith('data: ')))
            if not isinstance(data, dict) or event not in {'status','message','card','interrupt','error','done'}:
                raise ValueError('invalid envelope')
            identity = tuple(data.get(k) for k in ('thread_id','request_id','mode'))
            if not all(isinstance(v,str) and v for v in identity) or identity[2] not in {'model','offline'}:
                raise ValueError('invalid identity')
            if (self.thread and identity[0] != self.thread) or (self.identity and identity != self.identity):
                raise ValueError('envelope mismatch')
            if not self.frames and event != 'status':
                raise ValueError('missing start')
            if self.frames and self.frames[-1][0] == 'done':
                raise ValueError('data after done')
            if event in {'message','error'}:
                value = data.get('text' if event == 'message' else 'message')
                if not isinstance(value,str) or not value.strip():
                    raise ValueError('invalid message')
            if event == 'message' and data.get('stream_phase') not in {None,'preview','segment','final'}:
                raise ValueError('invalid message phase')
            if event == 'card' and (data.get('type') not in {'confirm','evidence','result'} or not isinstance(data.get('payload'),dict)):
                raise ValueError('invalid card')
            if event == 'done' and data.get('status') not in {'COMPLETED','FAILED','REJECTED','PENDING','NEEDS_CLARIFICATION','AWAITING_CONFIRMATION','AWAITING_AUTHENTICATION'}:
                raise ValueError('invalid final status')
            self.identity = identity
            self.frames.append((event,data))
            result.append((event,data))
        return result

    def finish(self):
        if self.buffer.strip() or not self.frames or self.frames[-1][0] != 'done':
            raise ValueError('incomplete stream')
        # Previews are provisional. Existing renderers consume only the final receipt.
        return [(event,data) for event,data in self.frames
                if event != 'message' or data.get('stream_phase') not in {'preview','segment'}]
