from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

app = FastAPI()

items = {1: {"id": 1, "name": "Item One"}}
next_id = 2

class Item(BaseModel):
    name: str


@app.get("/items/{item_id}")
def get_item(item_id: int):
    if item_id not in items:
        raise HTTPException(status_code=404, detail="Not found")
    return items[item_id]


@app.post("/items", status_code=201)
def create_item(item: Item):
    global next_id
    new_item = {"id": next_id, "name": item.name}
    items[next_id] = new_item
    next_id += 1
    return new_item


@app.put("/items/{item_id}")
def update_item(item_id: int, item: Item):
    if item_id not in items:
        raise HTTPException(status_code=404, detail="Not found")
    items[item_id]["name"] = item.name
    return items[item_id]


@app.delete("/items/{item_id}", status_code=204)
def delete_item(item_id: int):
    if item_id not in items:
        raise HTTPException(status_code=404, detail="Not found")
    del items[item_id]
