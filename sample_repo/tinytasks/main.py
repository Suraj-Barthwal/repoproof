import csv
import io

from fastapi import FastAPI, HTTPException, Response
from pydantic import BaseModel, Field

from . import auth, db

app = FastAPI()


class NewTask(BaseModel):
    title: str = Field(max_length=120)


class Credentials(BaseModel):
    username: str
    password: str


@app.post("/tasks", status_code=201)
def create_task(task: NewTask):
    return {"id": db.insert_task(task.title), "title": task.title}


@app.get("/tasks.csv")
def export_csv():
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["id", "title"])
    writer.writerows(db.all_tasks())
    return Response(buffer.getvalue(), media_type="text/csv")


@app.delete("/tasks/{task_id}", status_code=204)
def delete_task(task_id: int):
    db.delete_task(task_id)


@app.post("/login")
def login(body: Credentials):
    if not auth.allow_attempt(body.username):
        raise HTTPException(429, "Too many attempts")
    if not auth.verify(body.username, body.password):
        raise HTTPException(401, "Wrong username or password")
    return {"ok": True}
