from fastapi import FastAPI, HTTPException, Depends, Request, Cookie, File, Form, status, UploadFile
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, Response, RedirectResponse
import sqlalchemy
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from project_models import User, Base, async_session, engine, Problem, AdminResponse, ServiceRecord, Users_in_telegram
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
import jwt
from datetime import datetime, timedelta
import bcrypt
import secrets
import string
import stripe
from starlette.exceptions import HTTPException as StarletteHTTPException
from sqlalchemy import func

from tg_bot import send_msg

SECRET_KEY = 'YOUR_SECRET_KEY_HERE'

ALGORITHM = "HS256"

stripe.api_key = "YOUR_STRIPE_KEY_HERE"

app = FastAPI()
app.mount("/static", StaticFiles(directory="static"), name="static")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="token")

templates = Jinja2Templates(directory='templates')

async def get_session() -> AsyncSession:
    async with async_session() as session:
        yield session

def get_current_user(access_token: str = Cookie(None)):
    if not access_token:
        raise HTTPException(status_code=401, detail="Неавторизовано")
    try:
        payload = jwt.decode(access_token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id = payload.get("user_id")
        role = payload.get("role")
        if user_id is None or role is None:
            raise HTTPException(status_code=401)
        return user_id, role
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Недійсний токен")

def admin_required(user_data: tuple = Depends(get_current_user)) -> bool:
    user_id, role = user_data
    if role != "admin":
        raise HTTPException(status_code=403, detail="Доступ лише для адміністраторів")
    return True

@app.exception_handler(401)
async def auth_exception_handler(request: Request, exc: HTTPException):
    return RedirectResponse(url="/login?error=Будь ласка, увійдіть у систему")

@app.exception_handler(403)
async def custom_403_handler(request: Request, exc: HTTPException):
    return templates.TemplateResponse(request, "error.html", {
        "code": "403",
        "title": "ДОСТУП ЗАБОРОНЕНО",
        "message": "У вас недостатньо прав для входу в цей термінал. Спробуйте змінити ідентифікатор або зверніться до головного техніка."
    }, status_code=403)

@app.exception_handler(404)
async def custom_404_handler(request: Request, __):
    return templates.TemplateResponse(request, "error.html", {
        "code": "404", "title": "Сторінку не знайдено", "message": "Вибачте, але такої адреси не існує."
    }, status_code=404)

@app.exception_handler(500)
async def custom_500_handler(request: Request, __):
    return templates.TemplateResponse(request, "error.html", {
        "code": "500", "title": "Помилка сервера", "message": "Щось пішло не так на нашому боці."
    }, status_code=500)

@app.get("/")
async def home(request: Request):
    return templates.TemplateResponse(request, 'index.html')

@app.get("/register")
async def create_user1(request: Request):
    return templates.TemplateResponse(request, 'register.html')

def generate_code():
    alphabet = string.ascii_uppercase + string.digits
    return ''.join(secrets.choice(alphabet) for _ in range(6))

@app.post("/register")
async def create_user2(request: Request, username: str = Form(), password: str = Form(), email: str = Form(), session: AsyncSession = Depends(get_session)):
    new_user = User(username=username, email=email)
    new_user.set_password(raw_password=password)
    session.add(new_user)
    await session.commit()
    await session.refresh(new_user)

    tg_code = generate_code()
    user_in_tg = Users_in_telegram(tg_code=tg_code, user_in_site=new_user.id)
    session.add(user_in_tg)
    await session.commit()

    msg = f"Реєстрація успішна! Ваш код для Telegram: {tg_code}"
    return RedirectResponse(url=f"/login?message={msg}", status_code=status.HTTP_303_SEE_OTHER)

@app.get("/login")
async def aut_user1(request: Request, error: str = None, message: str = None):
    return templates.TemplateResponse(request, "login.html", {"error": error, "message": message})

@app.post("/login")
async def aut_user2(request: Request, form_data: OAuth2PasswordRequestForm = Depends(), session: AsyncSession = Depends(get_session)):
    user_select = await session.execute(select(User).filter(User.username == form_data.username))
    user = user_select.scalars().first()

    if not user or not user.verify_password(form_data.password):
        return RedirectResponse(url="/login?error=Пароль або логін невірний, спробуйте ще раз", status_code=status.HTTP_303_SEE_OTHER)

    token_data = {
        "user_id": user.id, "role": "admin" if user.is_admin else "user",
        "exp": datetime.utcnow() + timedelta(hours=24*3)
    }
    token = jwt.encode(token_data, SECRET_KEY, algorithm=ALGORITHM)

    response = RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
    response.set_cookie(
        key="access_token",
        value=token,
        httponly=True,
        max_age=60*60*24*3,
        samesite="lax",
        secure=True
    )
    return response

@app.get('/add_my_problem')
async def add_problem1(request: Request, user_data: tuple = Depends(get_current_user)):
    return templates.TemplateResponse(request, 'add_problem.html')

@app.post('/add_my_problem')
async def add_problem2(request: Request, title:str=Form(), description:str=Form(), wanted_time: str = Form(None),  img: UploadFile = File(None), current_user: User = Depends(get_current_user), session: AsyncSession = Depends(get_session)):
    img_path = None
    if img and img.filename:
        file_location = f"user_problem_image/{img.filename}"
        with open('static/'+ file_location, "wb+") as f:
            f.write(await img.read())
        img_path = file_location

    new_problem = Problem(title=title, description=description, user_id=current_user[0], image_url=img_path, wanted_time=wanted_time)
    session.add(new_problem)
    await session.commit()
    await session.refresh(new_problem)

    try:
        admin_query = await session.execute(select(User.id).filter(User.is_admin == True))
        admin_ids = admin_query.scalars().all()

        for admin_id in admin_ids:
            await send_msg(
                admin_id,
                f"🚨 НОВА ЗАЯВКА #{new_problem.id}\n"
                f"📌 Тема: {new_problem.title}\n"
                f"👤 Від: ID #{current_user[0]}\n"
                f"🕒 Час: {datetime.now().strftime('%H:%M')}"
            )
    except Exception as e:
        print(f"Помилка сповіщення адмінів: {e}")

    return RedirectResponse(url="/my_all_problems?message=Запит створено!", status_code=status.HTTP_303_SEE_OTHER)

@app.get('/new_problems')
async def user_problems(request: Request, session: AsyncSession = Depends(get_session), is_admin: int = Depends(admin_required)):
    res = await session.execute(select(Problem).filter_by(status="В обробці"))
    problems = res.scalars().all()
    return templates.TemplateResponse(request, "all_problems.html", {"problems": problems})

@app.get('/problem')
async def user_problem(problem_id: int, request: Request, session: AsyncSession = Depends(get_session), is_admin: int = Depends(admin_required)):
    problem = await session.get(Problem, problem_id)
    return templates.TemplateResponse(request, "problem_check.html", {"problem": problem})

@app.post('/problem')
async def take_problem(request: Request, current_user: tuple = Depends(get_current_user), id: int = Form(), session: AsyncSession = Depends(get_session), is_admin: int = Depends(admin_required)):
    problem = await session.get(Problem, id)
    if problem:
        problem.status = 'У роботі'
        problem.admin_id = current_user[0]
        await session.commit()

        await send_msg(problem.user_id, f"🛠 Ваша заявка '{problem.title}' прийнята в роботу техніком!")

    return RedirectResponse(url="/admin_problems?message=Заявку взято в роботу", status_code=status.HTTP_303_SEE_OTHER)

@app.get('/admin_problems')
async def admin_problems(request: Request, message: str = None, current_user: tuple = Depends(get_current_user), session: AsyncSession = Depends(get_session), is_admin: int = Depends(admin_required)):
    res = await session.execute(
        select(Problem).filter(
            Problem.admin_id == current_user[0],
            Problem.status != "Завершено"
        )
    )
    problems = res.scalars().all()
    return templates.TemplateResponse(request, 'admin_problems.html', {'problems': problems, 'message': message})

@app.get('/add_answer')
async def add_answer_get(problem_id: int, request: Request, session: AsyncSession = Depends(get_session), is_admin: int = Depends(admin_required)):
    problem = await session.get(Problem, problem_id)

    res = await session.execute(
        select(AdminResponse).filter_by(problem_id=problem_id).order_by(AdminResponse.id.asc())
    )
    previous_answers = res.scalars().all()

    return templates.TemplateResponse(request, 'add_answer.html', {
        'id': problem_id,
        'problem': problem,
        'previous_answers': previous_answers
    })

@app.post('/add_answer')
async def add_answer_post(request: Request, problem_id: int = Form(), current_user: tuple = Depends(get_current_user), message: str = Form(), session: AsyncSession = Depends(get_session), is_admin: int = Depends(admin_required)):
    new_answer = AdminResponse(message=message, admin_id=current_user[0], problem_id=problem_id)
    session.add(new_answer)
    problem = await session.get(Problem, problem_id)
    problem.status = 'Є відповідь'
    await session.commit()
    await send_msg(problem.user_id, f"🔔 На вашу заявку '{problem.title}' надійшла відповідь!")
    return RedirectResponse(url="/admin_problems?message=Відповідь надіслана!", status_code=status.HTTP_303_SEE_OTHER)

@app.post("/delete_problem")
async def delete_problem(request: Request, problem_id: int = Form(), session: AsyncSession = Depends(get_session), is_admin: int = Depends(admin_required)):
    problem = await session.get(Problem, problem_id)
    if problem:
        await session.execute(sqlalchemy.delete(AdminResponse).where(AdminResponse.problem_id == problem_id))
        await session.delete(problem)
        await session.commit()
        await send_msg(
            problem.user_id,
            f"⚠️ Вашу заявку '{problem.title}' було скасовано адміністратором або видалено із системи."
        )
    return RedirectResponse(url="/admin_problems?message=Видалено", status_code=status.HTTP_303_SEE_OTHER)

@app.get('/my_all_problems')
async def my_all_prblms(request: Request, message: str = None, current_user: tuple = Depends(get_current_user), session: AsyncSession = Depends(get_session)):
    res = await session.execute(select(Problem).filter_by(user_id=current_user[0]))
    problems = res.scalars().all()
    return templates.TemplateResponse(request, "all_my_problems.html", {"problems": problems, "message": message})


@app.get('/check_message')
async def check_message(id: int, request: Request, session: AsyncSession = Depends(get_session),
                        current_user: tuple = Depends(get_current_user)):
    problem = await session.get(Problem, id)
    res_ans = await session.execute(
        select(AdminResponse).filter_by(problem_id=id).order_by(AdminResponse.id.asc())
    )
    answers = res_ans.scalars().all()

    updated = False
    for answer in answers:
        if answer.message_status == "непрочитано":
            answer.message_status = "прочитано"
            updated = True

    if updated:
        await session.commit()

    return templates.TemplateResponse(request, 'check_message.html', {
        'problem': problem,
        'answers': answers
    })

@app.get('/all_problems_stats')
async def all_tickets_stats(request: Request, session: AsyncSession = Depends(get_session), is_admin: int = Depends(admin_required)):
    res = await session.execute(select(Problem).order_by(Problem.date_created.desc()))
    all_problems = res.scalars().all()

    stats = {"В обробці": 0, "У роботі": 0, "Є відповідь": 0, "Завершено": 0}
    for p in all_problems:
        if p.status in stats: stats[p.status] += 1

    sum_res = await session.execute(
        select(func.sum(ServiceRecord.price)).filter(ServiceRecord.is_paid == True)
    )
    total_revenue_kopeks = sum_res.scalar() or 0
    total_revenue = total_revenue_kopeks / 100  # Переводимо в гривні

    return templates.TemplateResponse(request, 'all_problems_stats.html', {
        'problems': all_problems,
        'stats': stats,
        'total_revenue': total_revenue
    })


@app.get('/admins_stats')
async def admins_stats(request: Request, session: AsyncSession = Depends(get_session), is_admin: int = Depends(admin_required)):
    query = (
        select(
            User.username,
            func.count(Problem.id).label("total_tasks"),
            func.sum(ServiceRecord.price).label("total_profit"),
            func.avg(ServiceRecord.price).label("avg_price")
        )
        .join(Problem, User.id == Problem.admin_id)
        .join(ServiceRecord, Problem.id == ServiceRecord.problem_id)
        .filter(Problem.status == "Завершено", ServiceRecord.is_paid == True)
        .group_by(User.username)
        .order_by(func.sum(ServiceRecord.price).desc())
    )

    res = await session.execute(query)
    admins_data = res.all()

    return templates.TemplateResponse(request, 'admins_stats.html', {
        'admins': admins_data
    })



@app.get('/service_complete')
async def service_complete_get(problem_id: int, request: Request):
    return templates.TemplateResponse(request, 'service_complete.html', {"problem_id": problem_id})

@app.post('/service_complete')
async def service_complete_post(request: Request, work_done: str = Form(), parts_used: str = Form(), price: int = Form(), problem_id: int = Form(), session: AsyncSession = Depends(get_session), is_admin: int = Depends(admin_required)):
    problem = await session.get(Problem, problem_id)
    warranty = f"# {problem_id}\nЗавершено: {datetime.utcnow()}\nГарантія: 180 днів."
    new_record = ServiceRecord(
        work_done=work_done,
        parts_used=parts_used,
        problem_id=problem_id,
        price=price * 100,
        warranty_info=warranty
    )
    session.add(new_record)
    problem.status = 'Завершено'
    await session.commit()
    await send_msg(problem.user_id,
                   f"✅ Робота за вашим запитом '{problem.title}' завершена. Вартість: {price} грн. Сплатіть у профілі, щоб отримати звіт.")
    return RedirectResponse(url="/admin_problems?message=Завершено", status_code=status.HTTP_303_SEE_OTHER)


@app.get("/create-checkout-session/{problem_id}")
async def create_checkout(problem_id: int, session: AsyncSession = Depends(get_session)):
    res = await session.execute(select(ServiceRecord).filter_by(problem_id=problem_id))
    record = res.scalars().first()

    checkout_session = stripe.checkout.Session.create(
        payment_method_types=['card'],
        line_items=[{
            'price_data': {
                'currency': 'uah',
                'product_data': {'name': f'Ремонт за запитом #{problem_id}'},
                'unit_amount': record.price,
            },
            'quantity': 1,
        }],
        mode='payment',
        success_url=f"http://localhost:8000/payment-success/{problem_id}",
        cancel_url=f"http://localhost:8000/profile",
    )
    return RedirectResponse(checkout_session.url, status_code=303)

@app.get("/payment-success/{problem_id}")
async def payment_success(problem_id: int, session: AsyncSession = Depends(get_session)):
    res = await session.execute(select(ServiceRecord).filter_by(problem_id=problem_id))
    record = res.scalars().first()
    if record:
        record.is_paid = True
        await session.commit()
    return RedirectResponse(url=f"/service_record_review?id={problem_id}", status_code=303)

@app.get('/service_record_review')
async def service_record_review(id: int, request: Request, session: AsyncSession = Depends(get_session)):
    problem = await session.get(Problem, id)
    res_rec = await session.execute(select(ServiceRecord).filter_by(problem_id=id))
    # Використовуємо scalars().first(), якщо талон має бути один
    record = res_rec.scalars().first()
    return templates.TemplateResponse(request, 'service_check.html', {'problem': problem, 'service_record': record})


@app.get('/profile')
async def profile(request: Request, user_data: tuple = Depends(get_current_user), session: AsyncSession = Depends(get_session)):
    user_id, role = user_data
    user = await session.get(User, user_id)

    res = await session.execute(select(Users_in_telegram).filter_by(user_in_site=user_id))
    tg_data = res.scalars().first()

    if not tg_data:
        new_code = generate_code()
        tg_data = Users_in_telegram(tg_code=new_code, user_in_site=user_id)
        session.add(tg_data)
        await session.commit()
        await session.refresh(tg_data)

    return templates.TemplateResponse(request, 'profile.html', {
        "user": user,
        "tg_code": tg_data.tg_code
    })

@app.post("/logout")
async def logout():
    response = RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    response.delete_cookie(key="access_token", path="/", httponly=True)
    return response

async def init_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

@app.on_event("startup")
async def on_startup():
    await init_db()