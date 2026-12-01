"""Assemble provider SSE chunks before allowing native tool execution."""
import json
from bankagent.agent.progress import current, checkpoint, QueryCancelled


class ToolStream:
    def __init__(self):
        self.content = ''
        self.reasoning = ''
        self.calls = {}
        self.finished = None

    def feed(self, body):
        choices = body.get('choices')
        if not choices and body.get('usage') is not None:
            return
        if not isinstance(choices, list) or len(choices) != 1:
            raise ValueError('stream shape')
        choice = choices[0]
        delta = choice.get('delta') or {}
        if delta.get('role', 'assistant') != 'assistant':
            raise ValueError('role')
        for key, field in (('content', 'content'), ('reasoning_content', 'reasoning')):
            text = delta.get(key)
            if text is not None:
                if not isinstance(text, str):raise ValueError('content')
                setattr(self, field, getattr(self, field)+text)
        for part in delta.get('tool_calls') or []:
            index = part['index']
            if type(index) is not int or not 0<=index<12:raise ValueError('call index')
            call = self.calls.setdefault(index, {'id':'', 'type':'function', 'function':{'name':'', 'arguments':''}})
            if part.get('type', 'function') != 'function':raise ValueError('tool type')
            if part.get('id'):
                if not isinstance(part['id'],str):raise ValueError('call id')
                call['id'] += part['id']
            for key in ('name', 'arguments'):
                value = (part.get('function') or {}).get(key)
                if value is not None:
                    if not isinstance(value, str):raise ValueError('function fragment')
                    call['function'][key] += value
        if choice.get('finish_reason') is not None:
            self.finished = choice['finish_reason']
        return delta

    def result(self):
        if self.finished not in ('stop', 'tool_calls'):
            raise ValueError('unfinished or truncated')
        result = {'role':'assistant', 'content':self.content or None}
        if self.calls:
            if sorted(self.calls) != list(range(len(self.calls))):raise ValueError('call sequence')
            result['tool_calls'] = [self.calls[i] for i in sorted(self.calls)]
        if self.reasoning:
            result['reasoning_content'] = self.reasoning
        return result


def complete_stream(model, payload, timeout, on_delta=None, max_bytes=256*1024):
    progress = current()
    checkpoint()
    if getattr(model, '_supports_stream', None) is False:
        return model._attempt(payload, tool_mode=True, timeout=timeout)
    stream = ToolStream()
    count, done, fallback = 0, False, False
    close = None
    try:
        with model._client.stream('POST', model._config.endpoint, json={**payload,'stream':True}, timeout=timeout,
                                  headers={'Authorization':f'Bearer {model._config.api_key}', 'Content-Type':'application/json'}) as response:
            if response.status_code in (400, 415, 422):
                fallback = True
            elif response.status_code != 200:
                model._last_error = f'http_{response.status_code}'
                raise RuntimeError('MODEL_HTTP_FAILURE')
            elif 'text/event-stream' not in response.headers.get('content-type', ''):
                content = bytearray()
                for chunk in response.iter_bytes():
                    checkpoint()
                    content.extend(chunk)
                    if len(content)>max_bytes:raise ValueError('oversized')
                body = json.loads(content)
                choice = body['choices'][0]
                if choice.get('finish_reason') not in ('stop', 'tool_calls'):raise ValueError('truncated')
                message = choice['message']
                model._supports_stream = False
                model._last_error = None
                return {key:message[key] for key in ('role','content','tool_calls','reasoning_content') if key in message}
            else:
                model._supports_stream = True
                close = response.close
                if progress:progress.close_response = close
                data = []
                for line in response.iter_lines():
                    checkpoint()
                    count += len(line.encode('utf-8'))+1
                    if count>max_bytes:raise ValueError('oversized')
                    if line.startswith('data:'):
                        data.append(line[5:].lstrip())
                    elif not line and data:
                        item = '\n'.join(data)
                        data = []
                        if item=='[DONE]':
                            done = True
                            break
                        delta = stream.feed(json.loads(item))
                        if on_delta and delta is not None:
                            on_delta(delta, stream)
                if not done:raise ValueError('incomplete stream')
                checkpoint()
                result = stream.result()
                model._last_error = None
                return result
    except QueryCancelled:
        raise
    except Exception:
        checkpoint()
        model._last_error = 'stream'
        raise RuntimeError('MODEL_STREAM_UNAVAILABLE') from None
    finally:
        if progress and progress.close_response is close:
            progress.close_response = None
    if fallback:
        checkpoint()
        model._supports_stream = False
        return model._attempt(payload, tool_mode=True, timeout=timeout)
