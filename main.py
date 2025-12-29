from fastapi import FastAPI, Request, Form, Depends
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from sqlalchemy import create_engine, Column, Integer, String, Float, DateTime, desc
from sqlalchemy.orm import sessionmaker, declarative_base, Session
from datetime import datetime, timedelta
from contextlib import asynccontextmanager  # 修复警告必须引入
import csv
import aiohttp
import os

# --- 数据库设置 ---
DATABASE_URL = "sqlite:///./cities.db"
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


class City(Base):
    __tablename__ = "cities"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, index=True)
    latitude = Column(Float)
    longitude = Column(Float)
    temperature = Column(Float, nullable=True)
    updated_at = Column(DateTime, nullable=True)


class DefaultCity(Base):
    __tablename__ = "default_cities"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True)
    latitude = Column(Float)
    longitude = Column(Float)


# 创建表
Base.metadata.create_all(bind=engine)


# --- 工具函数 ---
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


async def fetch_weather(latitude: float, longitude: float):
    """异步获取天气数据"""
    async with aiohttp.ClientSession() as session:
        url = f"https://api.open-meteo.com/v1/forecast?latitude={latitude}&longitude={longitude}&current_weather=true"
        try:
            async with session.get(url) as response:
                if response.status == 200:
                    data = await response.json()
                    return data["current_weather"]["temperature"]
        except Exception as e:
            print(f"Error fetching weather: {e}")
            return None
    return None


def populate_default_cities():
    """初始化默认城市数据"""
    db = SessionLocal()
    if not db.query(DefaultCity).first():
        try:
            # 确保你的 CSV 文件名为 cities.csv
            if os.path.exists("cities.csv"):
                with open("cities.csv", "r", encoding='utf-8') as f:
                    reader = csv.DictReader(f)
                    for row in reader:
                        # 兼容不同的CSV表头
                        name = row.get("city") or row.get("name")
                        lat = row.get("latitude")
                        lon = row.get("longitude")

                        if name and lat and lon:
                            db.add(DefaultCity(name=name, latitude=float(lat), longitude=float(lon)))
                db.commit()
                print("Default cities loaded from CSV.")
            else:
                print("Warning: cities.csv not found.")
        except Exception as e:
            print(f"Error loading CSV: {e}")
    db.close()


# --- 生命周期管理器 (修复 DeprecationWarning) ---
@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: 启动时执行
    populate_default_cities()
    yield
    # Shutdown: 关闭时执行 (此处无需操作)


# --- FastAPI 初始化 ---
app = FastAPI(lifespan=lifespan)
templates = Jinja2Templates(directory="templates")


# --- 路由 ---
@app.get("/")
async def read_root(request: Request, db: Session = Depends(get_db)):
    # 按温度降序排列
    cities = db.query(City).order_by(desc(City.temperature)).all()
    return templates.TemplateResponse("index.html", {"request": request, "cities": cities})


@app.post("/cities/add")
async def add_city(
        name: str = Form(...),
        latitude: float = Form(...),
        longitude: float = Form(...),
        db: Session = Depends(get_db)
):
    # 防止重复添加
    existing_city = db.query(City).filter(City.name == name).first()
    if not existing_city:
        city = City(name=name, latitude=latitude, longitude=longitude)
        db.add(city)
        db.commit()
    return RedirectResponse("/", status_code=303)


@app.post("/cities/remove/{city_id}")
async def remove_city(city_id: int, db: Session = Depends(get_db)):
    city = db.query(City).filter(City.id == city_id).first()
    if city:
        db.delete(city)
        db.commit()
    return RedirectResponse("/", status_code=303)


@app.post("/cities/reset")
async def reset_cities(db: Session = Depends(get_db)):
    db.query(City).delete()
    default_cities = db.query(DefaultCity).all()
    for default in default_cities:
        db.add(City(name=default.name, latitude=default.latitude, longitude=default.longitude))
    db.commit()
    return RedirectResponse("/", status_code=303)


@app.post("/cities/update")
async def update_weather(db: Session = Depends(get_db)):
    cities = db.query(City).all()
    for city in cities:
        # 15分钟更新限制
        if city.updated_at:
            time_diff = datetime.utcnow() - city.updated_at
            if time_diff < timedelta(minutes=15):
                continue

        temp = await fetch_weather(city.latitude, city.longitude)
        if temp is not None:
            city.temperature = temp
            city.updated_at = datetime.utcnow()

    db.commit()
    return RedirectResponse("/", status_code=303)