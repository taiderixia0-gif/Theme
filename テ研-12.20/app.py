import os
from datetime import date, timedelta
from functools import wraps

from authlib.integrations.flask_client import OAuth
from flask import Flask, abort, flash, redirect, render_template, request, url_for
from flask_login import (LoginManager, UserMixin, current_user, login_required,
                         login_user, logout_user)
from flask_sqlalchemy import SQLAlchemy
from werkzeug.middleware.proxy_fix import ProxyFix

LOAN_DAYS = 14
MAX_LOANS = 5


def get_database_url():
    url = os.environ.get("DATABASE_URL", "sqlite:///library.db")
    # 一部のクラウドは postgres:// を返すが、SQLAlchemy は postgresql:// が必要
    if url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql://", 1)
    return url


IS_PROD = bool(os.environ.get("RENDER") or os.environ.get("PRODUCTION"))

app = Flask(__name__)
# クラウドのリバースプロキシ越しでも https のURLを正しく生成する
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY", "dev-only-change-me"),
    SQLALCHEMY_DATABASE_URI=get_database_url(),
    SQLALCHEMY_ENGINE_OPTIONS={"pool_pre_ping": True},
    SESSION_COOKIE_SECURE=IS_PROD,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PREFERRED_URL_SCHEME="https" if IS_PROD else "http",
)
LIBRARIAN_EMAILS = {e.strip().lower()
                    for e in os.environ.get("LIBRARIAN_EMAILS", "").split(",") if e.strip()}
# 任意: 特定ドメインのGoogleアカウントだけ許可する(例: example.ac.jp)
ALLOWED_DOMAIN = os.environ.get("ALLOWED_EMAIL_DOMAIN", "").strip().lower()

db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = "login"
login_manager.login_message = "ログインしてください"

oauth = OAuth(app)
google = oauth.register(
    name="google",
    client_id=os.environ.get("GOOGLE_CLIENT_ID"),
    client_secret=os.environ.get("GOOGLE_CLIENT_SECRET"),
    server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
    client_kwargs={"scope": "openid email profile"},
)


# ---------- モデル ----------
class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    google_sub = db.Column(db.String(64), unique=True, nullable=False)  # Google側の不変ID
    email = db.Column(db.String(255), unique=True, nullable=False)
    name = db.Column(db.String(255))
    picture = db.Column(db.String(500))
    loans = db.relationship("Loan", back_populates="user")

    @property
    def is_librarian(self):
        return self.email.lower() in LIBRARIAN_EMAILS

    def active_loan_count(self):
        return Loan.query.filter_by(user_id=self.id, returned_on=None).count()


class Book(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(255), nullable=False)
    author = db.Column(db.String(255))
    isbn = db.Column(db.String(20))
    copies = db.relationship("Copy", back_populates="book")


class Copy(db.Model):
    id = db.Column(db.Integer, primary_key=True)  # 蔵書ID(バーコード番号として使う想定)
    book_id = db.Column(db.Integer, db.ForeignKey("book.id"), nullable=False)
    book = db.relationship("Book", back_populates="copies")
    loans = db.relationship("Loan", back_populates="copy")

    @property
    def current_loan(self):
        return Loan.query.filter_by(copy_id=self.id, returned_on=None).first()


class Loan(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    copy_id = db.Column(db.Integer, db.ForeignKey("copy.id"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    loaned_on = db.Column(db.Date, nullable=False)
    due_on = db.Column(db.Date, nullable=False)
    returned_on = db.Column(db.Date)
    copy = db.relationship("Copy", back_populates="loans")
    user = db.relationship("User", back_populates="loans")

    @property
    def overdue_days(self):
        end = self.returned_on or date.today()
        return max((end - self.due_on).days, 0)


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


def librarian_required(view):
    @wraps(view)
    @login_required
    def wrapped(*a, **kw):
        if not current_user.is_librarian:
            abort(403)
        return view(*a, **kw)
    return wrapped


# ---------- 認証 ----------
@app.route("/login")
def login():
    if not os.environ.get("GOOGLE_CLIENT_ID"):
        abort(500, "GOOGLE_CLIENT_ID が設定されていません")
    return google.authorize_redirect(url_for("auth_callback", _external=True))


@app.route("/auth/callback")
def auth_callback():
    token = google.authorize_access_token()
    info = token.get("userinfo") or {}
    if not info.get("email_verified"):
        flash("メールアドレスが確認できないGoogleアカウントです", "danger")
        return redirect(url_for("index"))
    if ALLOWED_DOMAIN and not info["email"].lower().endswith("@" + ALLOWED_DOMAIN):
        flash(f"{ALLOWED_DOMAIN} のアカウントでログインしてください", "danger")
        return redirect(url_for("index"))

    user = User.query.filter_by(google_sub=info["sub"]).first()
    if user is None:
        user = User(google_sub=info["sub"], email=info["email"])
        db.session.add(user)
    user.email = info["email"]
    user.name = info.get("name")
    user.picture = info.get("picture")
    db.session.commit()

    login_user(user)
    return redirect(url_for("my_loans"))


@app.route("/logout")
def logout():
    logout_user()
    return redirect(url_for("index"))


@app.route("/healthz")
def healthz():
    return "ok"


# ---------- 利用者向け ----------
@app.route("/")
def index():
    q = request.args.get("q", "").strip()
    query = Book.query
    if q:
        like = f"%{q}%"
        query = query.filter(Book.title.ilike(like) | Book.author.ilike(like)
                             | Book.isbn.ilike(like))
    return render_template("index.html", books=query.order_by(Book.title).all(), q=q)


@app.route("/my/loans")
@login_required
def my_loans():
    loans = (Loan.query.filter_by(user_id=current_user.id)
             .order_by(Loan.returned_on.is_(None).desc(), Loan.loaned_on.desc()).all())
    active = [l for l in loans if l.returned_on is None]
    history = [l for l in loans if l.returned_on is not None]
    return render_template("my_loans.html", active=active, history=history,
                           today=date.today(), max_loans=MAX_LOANS)


# ---------- 司書向け ----------
@app.route("/admin", methods=["GET", "POST"])
@librarian_required
def admin():
    if request.method == "POST":
        action = request.form["action"]
        if action == "add_book":
            book = Book(title=request.form["title"], author=request.form.get("author"),
                        isbn=request.form.get("isbn"))
            db.session.add(book)
            for _ in range(max(int(request.form.get("copies", 1)), 1)):
                book.copies.append(Copy())
            db.session.commit()
            flash("蔵書を登録しました", "success")
        elif action == "lend":
            copy = db.session.get(Copy, int(request.form["copy_id"]))
            user = User.query.filter_by(email=request.form["email"].strip()).first()
            if not copy:
                flash("その蔵書IDは存在しません", "danger")
            elif not user:
                flash("その利用者は未登録です(一度ログインしてもらう必要があります)", "danger")
            elif copy.current_loan:
                flash("この資料は貸出中です", "danger")
            elif user.active_loan_count() >= MAX_LOANS:
                flash(f"貸出上限({MAX_LOANS}冊)に達しています", "danger")
            else:
                db.session.add(Loan(copy=copy, user=user, loaned_on=date.today(),
                                    due_on=date.today() + timedelta(days=LOAN_DAYS)))
                db.session.commit()
                flash("貸出しました", "success")
        elif action == "return":
            loan = db.session.get(Loan, int(request.form["loan_id"]))
            if loan and not loan.returned_on:
                loan.returned_on = date.today()
                db.session.commit()
                flash("返却を受け付けました", "success")
        return redirect(url_for("admin"))

    active = Loan.query.filter_by(returned_on=None).order_by(Loan.due_on).all()
    return render_template("admin.html", active=active, today=date.today())


# ---------- 初期化 ----------
def seed_sample_data():
    if Book.query.first():
        return
    for t, a, i, n in [("吾輩は猫である", "夏目漱石", "9784101010014", 2),
                       ("銀河鉄道の夜", "宮沢賢治", "9784101090016", 1)]:
        b = Book(title=t, author=a, isbn=i)
        b.copies = [Copy() for _ in range(n)]
        db.session.add(b)
    db.session.commit()


def init_db():
    db.create_all()
    if os.environ.get("SEED_SAMPLE_DATA") == "1":
        seed_sample_data()


# 起動時にテーブルを自動作成(gunicorn 経由でも実行される)
with app.app_context():
    init_db()


if __name__ == "__main__":
    app.run(debug=True, port=5000)
