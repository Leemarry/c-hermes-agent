from fastapi import FastAPI

app = FastAPI(title="c-p Business Service · replace_me")


@app.get("/healthz")
async def healthz():
    return {"status": "ok", "service": "replace_me"}
