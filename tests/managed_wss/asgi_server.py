"""Expose the synthetic login on the same HTTPS origin as the real Streamlit gate.

Run only via test_managed_wss_listener.py; never deploy or use real credentials.
"""
import os
from pathlib import Path

import streamlit as st
from starlette.responses import JSONResponse
from starlette.routing import Route
from fixture_state import COOKIE, COHORT, issue


async def synthetic_login(request):
    origin = "https://" + request.headers.get("host", "")
    if (request.client is None or request.client.host != "127.0.0.1"
            or request.url.scheme != "https" or origin != os.environ["ZHENGXU_QA_ORIGIN"]
            or request.headers.get("origin") != origin):
        return JSONResponse({"ok":False}, status_code=403)
    cohort = request.path_params["cohort"]
    if cohort not in COHORT:
        return JSONResponse({"ok":False}, status_code=404)
    response = JSONResponse({"ok":True}, headers={"Cache-Control":"no-store"})
    response.set_cookie(COOKIE, issue(cohort, request.cookies.get(COOKIE)),
                        secure=True, httponly=True, samesite="strict", path="/", max_age=120)
    return response


app = st.App(Path(__file__).with_name("gate.py"),
             routes=[Route("/__qa_login/{cohort}", synthetic_login, methods=["POST"])])
