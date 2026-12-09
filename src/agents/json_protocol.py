"""Extract the final JSON object without mistaking prose or nested braces for JSON."""
import json
import math
import re


def _reject_constant(value):
    raise ValueError(f'Non-finite JSON number: {value}')


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'Duplicate JSON field: {key}')
        result[key] = value
    return result


def _finite_float(value):
    result = float(value)
    if not math.isfinite(result):
        raise ValueError('Non-finite JSON number')
    return result


def strict_json_decoder():
    return json.JSONDecoder(parse_constant=_reject_constant, parse_float=_finite_float,
                            object_pairs_hook=_unique_pairs)


def extract_json_object(text):
    if not text or not text.strip():
        return None
    # Regex isolates code fences/object starts; raw_decode handles nested objects,
    # escaped quotes and braces in strings (a greedy brace regex cannot do that).
    fenced = re.findall(r'```(?:json)?\s*\n?([\s\S]*?)```', text, re.IGNORECASE)
    decoder = strict_json_decoder()
    objects = []
    for candidate in fenced or [text]:
        consumed = 0
        for match in re.finditer(r'\{', candidate):
            if match.start() < consumed:
                continue
            try:
                value, length = decoder.raw_decode(candidate[match.start():])
            except json.JSONDecodeError:
                continue
            consumed = match.start() + length
            if isinstance(value, dict):
                objects.append(value)
    if not objects:
        raise ValueError('final_answner 未返回有效 JSON 对象')
    if len(objects) != 1:
        raise ValueError('final_answner 返回多个 JSON 对象，无法确定最终结果')
    return objects[0] or None
