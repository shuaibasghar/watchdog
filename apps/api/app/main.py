from fastapi import FastAPI

app = FastAPI(title="WatchDog API")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}

