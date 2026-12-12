"""Run a downloaded ZhengXu public-quote task on a loopback model service."""

import argparse
from datetime import datetime
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from pathlib import Path
import re
import urllib.error
import urllib.request
from uuid import UUID


VERSION = 1
CHECKS = {
    "price_history": "核對更長期間的日線及行情來源",
    "session": "核對交易時段及該根 K 棒的完整性",
    "company_disclosures": "核對公司公告與財報日期",
    "market_context": "比較大盤與同產業的行情",
    "liquidity": "核對成交量與流動性",
    "costs": "核對成本及可實際成交的價格",
}
PROVIDERS = {"ollama": "Ollama", "lm-studio": "LM Studio"}
PORT = {"ollama": 11434, "lm-studio": 1234}
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./:-]{0,149}")
MAX_PACKET = 16000
MAX_RESPONSE = 524288
OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {"checks": {"type": "array", "minItems": 2, "maxItems": 3,
                              "items": {"type": "string", "enum": list(CHECKS)}}},
    "required": ["checks"],
    "additionalProperties": False,
}


def packet_bytes(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def make_task(run_id, evidence):
    task = {"version": VERSION, "run_id": str(UUID(run_id)), "quote": evidence}
    task["task_digest"] = hashlib.sha256(packet_bytes(task)).hexdigest()
    return task


def validate_task(task):
    if (not isinstance(task, dict) or set(task) != {"version","run_id","quote","task_digest"}
            or type(task["version"]) is not int or task["version"] != VERSION):
        raise ValueError("無法辨識這份研究任務。")
    quote = task["quote"]
    if (not isinstance(quote, dict) or set(quote) != {"symbol","day","source","currency","price","status"}
            or any(not isinstance(value,str) or not value.strip() or len(value)>180 for value in quote.values())
            or not re.fullmatch(r"\^?[A-Z0-9][A-Z0-9.=^\-]{0,23}",quote["symbol"])
            or quote["status"] not in ("available","last_valid")):
        raise ValueError("研究任務缺少可核對的公開日線。")
    try:
        price = Decimal(quote["price"])
        datetime.fromisoformat(quote["day"])
        expected = make_task(task["run_id"],quote)
    except (ValueError, AttributeError, TypeError, InvalidOperation):
        raise ValueError("研究任務的日期、價格或識別碼有誤。") from None
    if not price.is_finite() or price<=0 or task!=expected:
        raise ValueError("研究任務與匯出的證據指紋不符。")
    return task


def validate_checks(value):
    choices = value.get("checks") if isinstance(value,dict) and set(value)=={"checks"} else None
    if (not isinstance(choices,list) or not 2<=len(choices)<=3
            or any(not isinstance(item,str) or item not in CHECKS for item in choices)
            or len(set(choices))!=len(choices)):
        raise ValueError("模型的回傳未通過查核項目格式驗證。")
    return choices


def validate_result(value, task):
    if (not isinstance(value,dict)
            or set(value)!={"version","run_id","task_digest","provider","model","checks"}
            or type(value["version"]) is not int or value["version"]!=VERSION
            or value["run_id"]!=task["run_id"] or value["task_digest"]!=task["task_digest"]
            or not isinstance(value["provider"],str) or value["provider"] not in PROVIDERS
            or not isinstance(value["model"],str) or not MODEL_ID.fullmatch(value["model"])):
        raise ValueError("結果檔和目前研究任務不符。")
    validate_checks({"checks":value["checks"]})
    return value


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _request(provider, path, payload=None, *, timeout=8):
    headers = {"Accept":"application/json"}
    if provider == "lm-studio":
        token = os.environ.get("GVI_LOCAL_LM_STUDIO_TOKEN", "").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"
    if payload is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(f"http://127.0.0.1:{PORT[provider]}{path}",
                                     data=None if payload is None else packet_bytes(payload), headers=headers)
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    with client.open(request,timeout=timeout) as response:
        body = response.read(MAX_RESPONSE+1)
        if len(body)>MAX_RESPONSE:
            raise ValueError("本機模型的回應超出處理上限。")
    return json.loads(body)


def _available_locally(provider, model):
    if provider == "ollama":
        items = _request(provider,"/api/tags").get("models",[])
        names = {item.get("model") for item in items if isinstance(item,dict) and isinstance(item.get("model"),str)
                 and type(item.get("size")) is int and item["size"]>0
                 and not item.get("remote_host") and not item.get("remote_model")}
        if model not in names and f"{model}:latest" not in names:
            raise ValueError("Ollama 尚未有這個本機模型。")
    else:
        items = _request(provider,"/v1/models").get("data",[])
        if not any(isinstance(item,dict) and item.get("id")==model for item in items):
            raise ValueError("LM Studio 尚未提供這個本機模型。")


def execute_task(task, provider, model):
    validate_task(task)
    if provider not in PROVIDERS or not MODEL_ID.fullmatch(model) or "cloud" in model.lower():
        raise ValueError("請指定可識別的本機模型。")
    _available_locally(provider,model)
    messages = [
        {"role":"system","content":(
            "依據一筆公開日 K 行情，評估仍需查證的事項。只用 JSON 回覆，"
            "以 checks 輸出二至三個不同且依重要性排序的選項。"
            "可選：" + "；".join(f"{key}={label}" for key,label in CHECKS.items())
        )},
        {"role":"user","content":packet_bytes(task["quote"]).decode("utf-8")},
    ]
    if provider == "ollama":
        answer = _request(provider,"/api/chat",{"model":model,"messages":messages,"stream":False,
                           "format":OUTPUT_SCHEMA,"think":False,"options":{"temperature":0,"num_predict":256}},timeout=180)
        if answer.get("done") is not True or answer.get("done_reason") != "stop":
            raise ValueError("Ollama 尚未完成回傳。")
        message = answer["message"]
    else:
        answer = _request(provider,"/v1/chat/completions",{"model":model,"messages":messages,"stream":False,
                           "temperature":0,"max_tokens":256,"response_format":{"type":"json_schema","json_schema":{
                               "name":"review_priorities","strict":True,"schema":OUTPUT_SCHEMA}}},timeout=180)
        selection = answer["choices"][0]
        if selection.get("finish_reason") != "stop":
            raise ValueError("LM Studio 尚未完整回傳。")
        message = selection["message"]
    if message.get("role") != "assistant" or message.get("tool_calls"):
        raise ValueError("回傳內容未通過研究用途查核。")
    return validate_result({"version":VERSION,"run_id":task["run_id"],"task_digest":task["task_digest"],
                            "provider":provider,"model":model,"checks":validate_checks(json.loads(message["content"]))},task)


def main():
    parser = argparse.ArgumentParser(description="在本機模型處理正序下載的公開日線研究任務。")
    parser.add_argument("task", type=Path)
    parser.add_argument("--provider", choices=tuple(PROVIDERS), required=True)
    parser.add_argument("--model", required=True)
    args = parser.parse_args()
    output = args.task.with_name(args.task.stem+"-result.json")
    try:
        with args.task.open("rb") as handle:
            raw = handle.read(MAX_PACKET+1)
        if len(raw)>MAX_PACKET:
            raise ValueError("研究任務檔超出處理上限。")
        result = execute_task(json.loads(raw),args.provider,args.model)
        with output.open("xb") as handle:
            handle.write(packet_bytes(result)+b"\n")
    except FileExistsError:
        print("結果檔已存在。請保留原件並改用不同檔名的任務副本。")
        return 1
    except (urllib.error.URLError, TimeoutError, OSError):
        print("無法讀取任務或連線本機模型。請確認服務仍在本機執行。")
        return 1
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError):
        print("研究任務、可用模型或模型回傳未通過檢查。請確認任務檔及模型後重試。")
        return 1
    print(f"已儲存可匯入正序的結果 {output.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
