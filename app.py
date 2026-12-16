import os, re, json, random, secrets, hashlib
from io import BytesIO
from datetime import datetime, timedelta
from modulefinder import Module
from flask_mail import Mail, Message
from flask import (Flask, render_template, request, redirect, url_for,
                   session, flash, abort, send_file, jsonify, app)
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfgen import canvas as pdf_canvas
from reportlab.lib.units import cm
from reportlab.lib.colors import HexColor
from reportlab.lib.utils import ImageReader
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from dotenv import load_dotenv
import qrcode
import mimetypes
import cloudinary
import cloudinary.uploader

mimetypes.add_type("text/css", ".css")
mimetypes.add_type("application/javascript", ".js")
load_dotenv()


@app.route('/health')
def health():
    return 'OK', 200

cloudinary.config(
    cloud_name=os.getenv('CLOUDINARY_CLOUD_NAME'),
    api_key=os.getenv('CLOUDINARY_API_KEY'),
    api_secret=os.getenv('CLOUDINARY_API_SECRET'),
    secure=True
)


BASE_DIR = os.path.abspath(os.path.dirname(__file__))
UPLOAD_FOLDER = os.path.join(BASE_DIR, 'static', 'uploads')
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

app = Flask(__name__)
app.config['SECRET_KEY'] = os.getenv('SECRET_KEY', 'troque-esta-chave-em-producao')

# ============================ BD: PostgreSQL (prod) / SQLite (dev) ============================
DATABASE_URL = os.getenv('DATABASE_URL')

if DATABASE_URL:
    if DATABASE_URL.startswith('postgres://'):
        DATABASE_URL = DATABASE_URL.replace('postgres://', 'postgresql://', 1)
    app.config['SQLALCHEMY_DATABASE_URI'] = DATABASE_URL
else:
    # Fallback local para desenvolvimento
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + os.path.join(BASE_DIR, 'cursos.db')

# Opções essenciais para Neon (evitam erros de ligação após suspensão)
app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
    'pool_pre_ping': True,   # Testa a ligação antes de a usar
    'pool_recycle': 300,     # Recicla ligações a cada 5 minutos (antes do timeout do Neon)
}


app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
app.config['MAX_CONTENT_LENGTH'] = 200 * 1024 * 1024
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=30)

db = SQLAlchemy(app)

app.config['MAIL_SERVER'] = os.getenv('MAIL_SERVER', 'smtp.gmail.com')
app.config['MAIL_PORT'] = int(os.getenv('MAIL_PORT', 587))
app.config['MAIL_USE_TLS'] = os.getenv('MAIL_USE_TLS', 'True') == 'True'
app.config['MAIL_USERNAME'] = os.getenv('MAIL_USERNAME') # O teu email
app.config['MAIL_PASSWORD'] = os.getenv('MAIL_PASSWORD') # A tua App Password
app.config['MAIL_DEFAULT_SENDER'] = os.getenv('MAIL_USERNAME')
mail = Mail(app)

# ============================ Rate limiting ============================
limiter = Limiter(
    key_func=get_remote_address,
    app=app,
    storage_uri=os.getenv('RATELIMIT_STORAGE_URI', 'memory://'),
    default_limits=[],
)

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
UPLOAD_FOLDER = os.path.join(BASE_DIR, 'static', 'uploads')
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

app = Flask(__name__)
app.config['SECRET_KEY'] = 'troque-esta-chave-em-producao'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + os.path.join(BASE_DIR, 'cursos.db')
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
app.config['MAX_CONTENT_LENGTH'] = 200 * 1024 * 1024        # 200 MB global
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=30)

db = SQLAlchemy(app)

# Configuração dos tipos de material do formador
MATERIAL_TYPES = {
    'text':  {'label': 'Conteúdo normal', 'exts': [],                          'max_mb': 0,   'icon': '📝'},
    'pdf':   {'label': 'Documento PDF',   'exts': ['pdf'],                     'max_mb': 20,  'icon': '📄'},
    'audio': {'label': 'Áudio',           'exts': ['mp3','wav','ogg','m4a'],   'max_mb': 25,  'icon': '🎧'},
    'video': {'label': 'Vídeo curto',     'exts': ['mp4','webm'],              'max_mb': 100, 'icon': '🎬'},
    'image': {'label': 'Imagem',          'exts': ['png','jpg','jpeg','gif'],  'max_mb': 8,   'icon': '🖼️'},
}

# ---------- helpers ----------
def allowed_file(filename, mat_type):
    if '.' not in filename:
        return False
    ext = filename.rsplit('.', 1)[1].lower()
    return ext in MATERIAL_TYPES[mat_type]['exts']


def validate_bi(bi):
    bi = (bi or '').strip().upper()
    # Formato clássico de Angola: 9 dígitos + 2 letras + 3 dígitos
    if re.fullmatch(r'\d{9}[A-Z]{2}\d{3}', bi):
        return True
    # Formato genérico: 8-15 alfanuméricos
    return bool(re.fullmatch(r'[A-Z0-9]{8,15}', bi))


@app.before_request
def keep_session_alive():
    session.permanent = True

def _upload_to_cloudinary(file_storage, folder="geral"):
    """Faz upload de um ficheiro para o Cloudinary e devolve o URL seguro."""
    if not file_storage or not file_storage.filename:
        return None
    try:
        result = cloudinary.uploader.upload(
            file_storage,
            folder=f"academy/{folder}",
            resource_type="auto"  # deteta automaticamente imagem, vídeo, pdf...
        )
        return result['secure_url']
    except Exception as e:
        print(f"❌ Erro no upload para Cloudinary: {e}")
        return None

# ============================ MODELOS ============================
class Trainer(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password = db.Column(db.String(255), nullable=False)
    is_admin = db.Column(db.Boolean, default=False)
    courses = db.relationship('Course', backref='trainer', lazy=True)


class Course(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(150), nullable=False)
    description = db.Column(db.Text)
    category = db.Column(db.String(60), default='Geral')
    code = db.Column(db.String(20), unique=True, nullable=False)
    cover_image = db.Column(db.String(255))  # NOVO: Imagem de Capa
    trainer_id = db.Column(db.Integer, db.ForeignKey('trainer.id'), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    modules = db.relationship('Module', backref='course', lazy=True, cascade='all, delete-orphan')
    enrollments = db.relationship('Enrollment', backref='course', lazy=True, cascade='all, delete-orphan')


class Module(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    course_id = db.Column(db.Integer, db.ForeignKey('course.id'), nullable=False)
    title = db.Column(db.String(150), nullable=False)
    order = db.Column(db.Integer, default=1)
    passing_grade = db.Column(db.Integer, default=10)
    allow_retake = db.Column(db.Boolean, default=True)
    shuffle_questions = db.Column(db.Boolean, default=False)
    time_limit_minutes = db.Column(db.Integer)
    materials = db.relationship('Material', backref='module', lazy=True, cascade='all, delete-orphan')
    questions = db.relationship('Question', backref='module', lazy=True, cascade='all, delete-orphan')


class Material(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    module_id = db.Column(db.Integer, db.ForeignKey('module.id'), nullable=False)
    title = db.Column(db.String(150), nullable=False)
    description = db.Column(db.Text)
    type = db.Column(db.String(20), default='text')
    content = db.Column(db.Text)
    file_path = db.Column(db.String(255))
    is_today = db.Column(db.Boolean, default=False)
    order = db.Column(db.Integer, default=1)
    # NOVOS CAMPOS DE AGENDAMENTO E RESTRIÇÃO
    publish_at = db.Column(db.DateTime)
    is_restricted = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    views = db.relationship('MaterialView', backref='material', lazy=True, cascade='all, delete-orphan')


class MaterialAccess(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    material_id = db.Column(db.Integer, db.ForeignKey('material.id'), nullable=False)
    enrollment_id = db.Column(db.Integer, db.ForeignKey('enrollment.id'), nullable=False)


class MaterialView(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    material_id = db.Column(db.Integer, db.ForeignKey('material.id'), nullable=False)
    enrollment_id = db.Column(db.Integer, db.ForeignKey('enrollment.id'), nullable=False)
    viewed_at = db.Column(db.DateTime, default=datetime.utcnow)
    __table_args__ = (db.UniqueConstraint('material_id', 'enrollment_id', name='uq_mv'),)


class Question(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    module_id = db.Column(db.Integer, db.ForeignKey('module.id'), nullable=False)
    text = db.Column(db.Text, nullable=False)
    option_a = db.Column(db.String(255), nullable=False)
    option_b = db.Column(db.String(255), nullable=False)
    option_c = db.Column(db.String(255))
    option_d = db.Column(db.String(255))
    correct = db.Column(db.String(1), nullable=False)

class Enrollment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    course_id = db.Column(db.Integer, db.ForeignKey('course.id'), nullable=False)
    full_name = db.Column(db.String(150), nullable=False)
    bi = db.Column(db.String(50), nullable=False)
    email = db.Column(db.String(120))
    password_hash = db.Column(db.String(255))
    # NOVOS CAMPOS DE DOCUMENTOS
    bi_doc_path = db.Column(db.String(255))
    cert_doc_path = db.Column(db.String(255))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    last_seen = db.Column(db.DateTime, default=datetime.utcnow)
    doubts = db.relationship('Doubt', backref='enrollment', lazy=True, cascade='all, delete-orphan')
    results = db.relationship('Result', backref='enrollment', lazy=True, cascade='all, delete-orphan')
    views = db.relationship('MaterialView', backref='enrollment', lazy=True, cascade='all, delete-orphan')


class Doubt(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    enrollment_id = db.Column(db.Integer, db.ForeignKey('enrollment.id'), nullable=False)
    module_id = db.Column(db.Integer, db.ForeignKey('module.id'))
    text = db.Column(db.Text, nullable=False)
    answer = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    answered_at = db.Column(db.DateTime)
    is_read_by_trainer = db.Column(db.Boolean, default=False)
    is_read_by_student = db.Column(db.Boolean, default=True)
    resolved = db.Column(db.Boolean, default=False)


class Result(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    enrollment_id = db.Column(db.Integer, db.ForeignKey('enrollment.id'), nullable=False)
    module_id = db.Column(db.Integer, db.ForeignKey('module.id'), nullable=False)
    attempt = db.Column(db.Integer, default=1)
    score = db.Column(db.Integer)
    total = db.Column(db.Integer)
    answers_json = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class ForumPost(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    course_id = db.Column(db.Integer, db.ForeignKey('course.id'), nullable=False)
    enrollment_id = db.Column(db.Integer, db.ForeignKey('enrollment.id'), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    text = db.Column(db.Text, nullable=False)
    is_pinned = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    replies = db.relationship('ForumReply', backref='post', lazy=True, cascade='all, delete-orphan', order_by='ForumReply.created_at')
    enrollment = db.relationship('Enrollment')
    course = db.relationship('Course')


class ForumReply(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    post_id = db.Column(db.Integer, db.ForeignKey('forum_post.id'), nullable=False)
    enrollment_id = db.Column(db.Integer, db.ForeignKey('enrollment.id'))
    trainer_id = db.Column(db.Integer, db.ForeignKey('trainer.id'))
    text = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    enrollment = db.relationship('Enrollment')
    trainer = db.relationship('Trainer')


class Certificate(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    enrollment_id = db.Column(db.Integer, db.ForeignKey('enrollment.id'), nullable=False)
    course_id = db.Column(db.Integer, db.ForeignKey('course.id'), nullable=False)
    code = db.Column(db.String(50), unique=True, nullable=False)
    signature_hash = db.Column(db.String(128))
    issued_at = db.Column(db.DateTime, default=datetime.utcnow)
    enrollment = db.relationship('Enrollment')
    course = db.relationship('Course')
# ================================================================

class CarouselImage(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    image_file = db.Column(db.String(255), nullable=False)
    title = db.Column(db.String(150))
    subtitle = db.Column(db.String(255))
    link_url = db.Column(db.String(255))
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

class Payment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    enrollment_id = db.Column(db.Integer, db.ForeignKey('enrollment.id'), nullable=False)
    receipt_path = db.Column(db.String(255), nullable=False)
    status = db.Column(db.String(20), default='pending') # pending, approved, rejected
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    enrollment = db.relationship('Enrollment', backref='payments')


# ---------- helpers de dúvidas/avaliação ----------
def _pending_doubts_for_trainer(trainer_id):
    return (Doubt.query
            .join(Enrollment, Doubt.enrollment_id == Enrollment.id)
            .join(Course, Enrollment.course_id == Course.id)
            .filter(Course.trainer_id == trainer_id, Doubt.answer.is_(None))
            .count())


def _unread_answers_for_student(enrollment_id):
    return Doubt.query.filter_by(enrollment_id=enrollment_id,
                                 is_read_by_student=False).filter(
                                 Doubt.answer.isnot(None)).count()


@app.context_processor
def inject_badges():
    trainer_badge = 0
    student_badge = 0
    if session.get('trainer_id'):
        trainer_badge = _pending_doubts_for_trainer(session['trainer_id'])
    if session.get('student_id'):
        student_badge = _unread_answers_for_student(session['student_id'])
    return dict(trainer_badge=trainer_badge, student_badge=student_badge)


def _result_stats(module):
    """Devolve dict com estatísticas de uma avaliação."""
    results = (Result.query
               .filter_by(module_id=module.id)
               .order_by(Result.created_at.desc()).all())

    # apenas a melhor tentativa por formando
    best = {}
    for r in results:
        cur = best.get(r.enrollment_id)
        nota = round(r.score / r.total * 20, 1) if r.total else 0
        if cur is None or nota > cur['nota']:
            best[r.enrollment_id] = {'nota': nota, 'r': r}

    notas = [v['nota'] for v in best.values()]
    aprovados = sum(1 for n in notas if n >= module.passing_grade)
    return {
        'total_attempts': len(results),
        'total_students': len(best),
        'avg_grade': round(sum(notas) / len(notas), 1) if notas else 0,
        'approved': aprovados,
        'failed': len(best) - aprovados,
        'approval_rate': round(aprovados / len(best) * 100) if best else 0,
        'best_results': sorted(best.values(), key=lambda x: -x['nota'])[:10],
    }
# ---------- certificado: elegibilidade ----------
def _certificate_eligibility(enrollment):
    modules_with_questions = [m for m in enrollment.course.modules if m.questions]

    best_by_module = {}
    for r in enrollment.results:
        nota = round(r.score / r.total * 20, 1) if r.total else 0
        cur = best_by_module.get(r.module_id)
        if cur is None or nota > cur:
            best_by_module[r.module_id] = nota

    details, all_passed = [], True
    for m in sorted(modules_with_questions, key=lambda x: x.order):
        nota = best_by_module.get(m.id)
        passed = nota is not None and nota >= m.passing_grade
        if not passed:
            all_passed = False
        details.append({'module': m, 'nota': nota, 'passed': passed})

    # NOVO: Verifica se o pagamento foi aprovado pelo Super Admin
    payment_approved = Payment.query.filter_by(enrollment_id=enrollment.id, status='approved').first() is not None

    return all_passed, details, payment_approved


# ---------- fórum: acesso ----------
def _forum_access(course):
    """Devolve ('student', enrollment) | ('trainer', trainer) | None."""
    if session.get('student_id'):
        e = Enrollment.query.get(session['student_id'])
        if e and e.course_id == course.id:
            return ('student', e)
    if session.get('trainer_id'):
        t = Trainer.query.get(session['trainer_id'])
        if t and course.trainer_id == t.id:
            return ('trainer', t)
    return None

# ---------- dashboard global ----------
def _trainer_global_stats(trainer):
    courses = trainer.courses
    course_ids = [c.id for c in courses]
    module_ids = [m.id for c in courses for m in c.modules]

    # resultados agregados
    results = (Result.query.filter(Result.module_id.in_(module_ids)).all()
               if module_ids else [])

    # melhor tentativa por (formando, módulo)
    best = {}
    for r in results:
        key = (r.enrollment_id, r.module_id)
        nota = round(r.score / r.total * 20, 1) if r.total else 0
        if key not in best or nota > best[key]['nota']:
            best[key] = {'nota': nota, 'r': r}

    notas = [v['nota'] for v in best.values()]
    module_by_id = {m.id: m for c in courses for m in c.modules}
    approved_attempts = sum(1 for k, v in best.items()
                            if v['nota'] >= module_by_id[k[1]].passing_grade)

    total_students = sum(len(c.enrollments) for c in courses)
    total_doubts = (Doubt.query
                    .join(Enrollment, Doubt.enrollment_id == Enrollment.id)
                    .filter(Enrollment.course_id.in_(course_ids)).count()
                    if course_ids else 0)
    pending_doubts = (Doubt.query
                      .join(Enrollment, Doubt.enrollment_id == Enrollment.id)
                      .filter(Enrollment.course_id.in_(course_ids),
                              Doubt.answer.is_(None)).count()
                      if course_ids else 0)
    certs_issued = (Certificate.query
                    .filter(Certificate.course_id.in_(course_ids)).count()
                    if course_ids else 0)
    forum_posts = (ForumPost.query
                   .filter(ForumPost.course_id.in_(course_ids)).count()
                   if course_ids else 0)

    # por curso
    per_course = []
    for c in courses:
        c_module_ids = [m.id for m in c.modules]
        c_best = {k: v for k, v in best.items() if k[1] in c_module_ids}
        c_notas = [v['nota'] for v in c_best.values()]
        per_course.append({
            'course': c,
            'students': len(c.enrollments),
            'avg_grade': round(sum(c_notas) / len(c_notas), 1) if c_notas else 0,
            'attempts': len(c_best),
            'certs': Certificate.query.filter_by(course_id=c.id).count(),
            'posts': ForumPost.query.filter_by(course_id=c.id).count(),
        })

    return {
        'courses': courses,
        'total_courses': len(courses),
        'total_students': total_students,
        'total_attempts': len(best),
        'avg_grade': round(sum(notas) / len(notas), 1) if notas else 0,
        'approval_rate': round(approved_attempts / len(best) * 100) if best else 0,
        'total_doubts': total_doubts,
        'pending_doubts': pending_doubts,
        'certs_issued': certs_issued,
        'forum_posts': forum_posts,
        'per_course': per_course,
    }

# ============================ MÓDULO 1 — ENTRADA DO FORMANDO ============================
@app.route('/')
def index():
    q = request.args.get('q', '').strip()
    cat = request.args.get('cat', '').strip()

    query = Course.query
    if q:
        like = f'%{q}%'
        query = query.filter(db.or_(Course.title.ilike(like), Course.description.ilike(like), Course.code.ilike(like)))
    if cat:
        query = query.filter(Course.category == cat)

    courses = query.order_by(Course.created_at.desc()).all()
    categories = db.session.query(Course.category).distinct().all()
    categories = [c[0] for c in categories if c[0]]

    # NOVO: Vai buscar as imagens do carrossel em vez das capas dos cursos
    carousel_images = CarouselImage.query.filter_by(is_active=True).order_by(CarouselImage.created_at.desc()).all()

    current_student = None
    if session.get('student_id'):
        current_student = Enrollment.query.get(session['student_id'])

    return render_template('index.html', courses=courses, categories=categories,
                           q=q, cat=cat, current_student=current_student,
                           carousel_images=carousel_images)

def _enviar_email(assunto, destinatario, corpo_html):
    if not app.config['MAIL_USERNAME']:
        print(f"⚠️ [AVISO] Email não configurado no .env. Simulação de envio para {destinatario}.")
        return
    try:
        msg = Message(assunto, recipients=[destinatario])
        msg.html = corpo_html
        mail.send(msg)
        print(f"✅ Email enviado para {destinatario}")
    except Exception as e:
        print(f"❌ Erro ao enviar email: {e}")

@app.route('/admin/carrossel', methods=['GET', 'POST'])
def admin_carousel():
    t = _require_super_admin()
    if not t or not t.is_admin: abort(403)  # Só o administrador principal pode aceder

    if request.method == 'POST':
        file = request.files.get('image')
        title = request.form.get('title', '').strip()
        subtitle = request.form.get('subtitle', '').strip()
        link_url = request.form.get('link_url', '').strip()

        if file and file.filename:
            carousel_dir = os.path.join(app.config['UPLOAD_FOLDER'], 'carousel')
            os.makedirs(carousel_dir, exist_ok=True)

            ext = file.filename.rsplit('.', 1)[1].lower()
            if ext in ['jpg', 'jpeg', 'png', 'webp']:
                filename = f"carousel_{int(datetime.utcnow().timestamp())}.{ext}"
                file.save(os.path.join(carousel_dir, filename))

                img = CarouselImage(image_file=filename, title=title, subtitle=subtitle, link_url=link_url)
                db.session.add(img)
                db.session.commit()
                flash('Imagem adicionada ao carrossel!', 'success')
            else:
                flash('Formato inválido. Usa JPG, PNG ou WEBP.', 'error')

        return redirect(url_for('admin_carousel'))

    images = CarouselImage.query.order_by(CarouselImage.created_at.desc()).all()
    return render_template('admin_carousel.html', trainer=t, images=images)


@app.route('/admin/carrossel/<int:img_id>/apagar', methods=['POST'])
def delete_carousel(img_id):
    t = _require_super_admin()
    if not t or not t.is_admin: abort(403)
    img = CarouselImage.query.get_or_404(img_id)
    try:
        os.remove(os.path.join(app.config['UPLOAD_FOLDER'], 'carousel', img.image_file))
    except OSError:
        pass
    db.session.delete(img)
    db.session.commit()
    flash('Imagem removida do carrossel.', 'success')
    return redirect(url_for('admin_carousel'))


@app.route('/entrar', methods=['GET', 'POST'])
@limiter.limit("10 per minute; 40 per hour", methods=["POST"])
def student_login():
    if request.method == 'POST':
        bi = request.form.get('bi', '').strip().upper()
        pwd = request.form.get('password', '')
        e = (Enrollment.query.filter_by(bi=bi)
             .order_by(Enrollment.created_at.desc()).first())
        if not e or not e.password_hash or not check_password_hash(e.password_hash, pwd):
            flash('B.I. ou password incorretos.', 'error')
            return redirect(url_for('student_login'))
        session['student_id'] = e.id
        e.last_seen = datetime.utcnow()
        db.session.commit()

        all_enr = Enrollment.query.filter_by(bi=bi).all()
        if len(all_enr) > 1:
            return redirect(url_for('student_courses'))
        return redirect(url_for('student_room', enrollment_id=e.id))
    return render_template('student_login.html')
# ---------- lista de cursos do formando ----------
@app.route('/minhas-salas')
def student_courses():
    if not session.get('student_id'):
        return redirect(url_for('student_login'))
    current = Enrollment.query.get(session['student_id'])
    if not current:
        return redirect(url_for('student_login'))
    enrollments = (Enrollment.query.filter_by(bi=current.bi)
                   .order_by(Enrollment.created_at.desc()).all())
    return render_template('student_courses.html',
                           enrollments=enrollments, current=current)


@app.route('/sala/<int:enrollment_id>/ativar')
def activate_enrollment(enrollment_id):
    if not session.get('student_id'):
        return redirect(url_for('student_login'))
    current = Enrollment.query.get(session['student_id'])
    e = Enrollment.query.get_or_404(enrollment_id)
    if not current or e.bi != current.bi:
        abort(403)
    session['student_id'] = e.id
    return redirect(url_for('student_room', enrollment_id=e.id))


# ---------- alterar password ----------
@app.route('/sala/<int:enrollment_id>/password', methods=['GET', 'POST'])
@limiter.limit("10 per minute; 40 per hour", methods=["POST"])
def change_password(enrollment_id):
    e = _require_own_student(enrollment_id)
    if not e:
        return redirect(url_for('student_login'))
    if request.method == 'POST':
        old = request.form.get('old_password', '')
        new = request.form.get('new_password', '')
        new2 = request.form.get('new_password2', '')
        if not check_password_hash(e.password_hash, old):
            flash('Password atual incorreta.', 'error')
        elif len(new) < 6:
            flash('Nova password com mínimo 6 caracteres.', 'error')
        elif new != new2:
            flash('As passwords não coincidem.', 'error')
        else:
            new_hash = generate_password_hash(new)
            Enrollment.query.filter_by(bi=e.bi).update(
                {'password_hash': new_hash})
            db.session.commit()
            flash('Password alterada com sucesso.', 'success')
            return redirect(url_for('student_room', enrollment_id=e.id))
    return render_template('password_change.html', enrollment=e)


@app.route('/sala/<int:enrollment_id>/certificados')
def certificates_list(enrollment_id):
    e = _require_own_student(enrollment_id)
    if not e:
        return redirect(url_for('student_login'))

    all_enr = Enrollment.query.filter_by(bi=e.bi).all()
    items = []
    for enr in all_enr:
        # Recebe os 3 valores para cada inscrição
        exam_passed, _, payment_approved = _certificate_eligibility(enr)
        eligible = exam_passed and payment_approved

        cert = Certificate.query.filter_by(enrollment_id=enr.id).first()
        items.append({
            'enrollment': enr,
            'eligible': eligible,
            'payment_approved': payment_approved,
            'exam_passed': exam_passed,
            'cert': cert
        })

    return render_template('certificates_list.html', enrollment=e, certs=items)


@app.route('/sair')
def student_logout():
    session.pop('student_id', None)
    flash('Sessão de formando terminada.', 'success')
    return redirect(url_for('index'))


@app.route('/curso/<int:course_id>/inscrever', methods=['GET', 'POST'])
@limiter.limit("10 per minute; 40 per hour", methods=["POST"])
def enroll(course_id):
    course = Course.query.get_or_404(course_id)
    if request.method == 'POST':
        name = request.form.get('full_name', '').strip()
        bi = request.form.get('bi', '').strip().upper()
        email = request.form.get('email', '').strip().lower()  # NOVO
        password = request.form.get('password', '')
        password2 = request.form.get('password2', '')

        errors = []
        # ... validações do nome, bi e password ...
        if not email or '@' not in email:
            errors.append('Indica um email válido.')

        if errors:
            for err in errors: flash(err, 'error')
            return render_template('enroll.html', course=course, full_name=name, bi=bi)

        # ... lógica de verificação de BI existente ...

        # Se for novo aluno:
        e = Enrollment(course_id=course_id, full_name=name, bi=bi, email=email,
                       password_hash=generate_password_hash(password))
        db.session.add(e)
        db.session.commit()
        session['student_id'] = e.id

        # DISPARAR EMAIL DE INSCRIÇÃO
        corpo = f"""
        <h2>Olá, {name}!</h2>
        <p>A tua inscrição no curso <strong>{course.title}</strong> foi confirmada com sucesso.</p>
        <p>Já podes aceder à tua sala privada e começar a estudar.</p>
        <br>
        <p>Bons estudos!<br>Equipa AcademyInfotec</p>
        """
        _enviar_email("Inscrição Confirmada - AcademyInfotec", email, corpo)

        flash(f'Sala privada criada para {name}.', 'success')
        return redirect(url_for('student_room', enrollment_id=e.id))

    return render_template('enroll.html', course=course, full_name='', bi='')


def _require_own_student(enrollment_id):
    """Garante que o formando só acede à própria sala (via sessão)."""
    e = Enrollment.query.get_or_404(enrollment_id)
    if session.get('student_id') != e.id:
        flash('Faz login com o teu B.I. para entrar nesta sala.', 'error')
        return None
    e.last_seen = datetime.utcnow()
    db.session.commit()
    return e

# ============================ MÓDULO 2 — VISUALIZAR MATÉRIA ============================
@app.route('/sala/<int:enrollment_id>/material/<int:material_id>')
def view_material(enrollment_id, material_id):
    e = _require_own_student(enrollment_id)
    if not e:
        return redirect(url_for('student_login'))

    mat = Material.query.get_or_404(material_id)
    if mat.module.course_id != e.course_id:
        abort(403)

    # Registar visualização (idempotente)
    if not MaterialView.query.filter_by(material_id=mat.id,
                                        enrollment_id=e.id).first():
        db.session.add(MaterialView(material_id=mat.id, enrollment_id=e.id))
        db.session.commit()

    siblings = sorted(mat.module.materials, key=lambda m: m.order)
    idx = next((i for i, s in enumerate(siblings) if s.id == mat.id), 0)
    prev_mat = siblings[idx - 1] if idx > 0 else None
    next_mat = siblings[idx + 1] if idx < len(siblings) - 1 else None

    return render_template('material_view.html', enrollment=e, material=mat,
                           module=mat.module, prev_mat=prev_mat, next_mat=next_mat)

@app.route('/sala/<int:enrollment_id>/duvida', methods=['POST'])
def ask_doubt(enrollment_id):
    e = _require_own_student(enrollment_id)
    if not e:
        return redirect(url_for('student_login'))
    module_id = request.form.get('module_id') or None
    text = request.form.get('text', '').strip()
    if text:
        db.session.add(Doubt(enrollment_id=e.id,
                             module_id=int(module_id) if module_id else None,
                             text=text,
                             is_read_by_trainer=False,
                             is_read_by_student=True))
        db.session.commit()
        flash('Dúvida enviada ao formador!', 'success')
    return redirect(request.referrer or url_for('student_room', enrollment_id=e.id))

# ============================ ÁREA DO FORMADOR ============================
@app.route('/formador/login', methods=['GET', 'POST'])
def trainer_login():
    if request.method == 'POST':
        email = request.form['email'].strip().lower()
        pwd = request.form['password']
        t = Trainer.query.filter_by(email=email).first()

        # Garante que um admin NÃO entra na área do formador
        if t and check_password_hash(t.password, pwd) and not t.is_admin:
            session['trainer_id'] = t.id
            flash(f'Bem-vindo, {t.name}.', 'success')
            return redirect(url_for('trainer_dashboard'))

        flash('Credenciais inválidas ou conta de Administrador (use a área Admin).', 'error')
    return render_template('trainer_login.html')


@app.route('/formador/registo', methods=['GET', 'POST'])
def trainer_register():
    if request.method == 'POST':
        name = request.form['name'].strip()
        email = request.form['email'].strip().lower()
        pwd = request.form['password']

        if Trainer.query.filter_by(email=email).first():
            flash('Este email já está registado.', 'error')
            return redirect(url_for('trainer_register'))

        t = Trainer(name=name, email=email, password=generate_password_hash(pwd))
        db.session.add(t)
        db.session.commit()

        # Faz login automaticamente após o registo
        session['trainer_id'] = t.id
        flash('Conta de formador criada com sucesso!', 'success')
        return redirect(url_for('trainer_dashboard'))

    return render_template('trainer_register.html')


@app.route('/admin/login', methods=['GET', 'POST'])
def admin_login():
    if request.method == 'POST':
        email = request.form['email'].strip().lower()
        pwd = request.form['password']
        t = Trainer.query.filter_by(email=email).first()

        # Só entra se for admin
        if t and check_password_hash(t.password, pwd) and t.is_admin:
            session['admin_id'] = t.id
            flash(f'Bem-vindo ao Painel de Super Administrador, {t.name}.', 'success')
            return redirect(url_for('admin_dashboard'))

        flash('Credenciais inválidas ou sem permissão de Super Admin.', 'error')
    return render_template('admin_login.html')


@app.route('/admin/logout')
def admin_logout():
    session.pop('admin_id', None)
    flash('Sessão de Administrador terminada.', 'success')
    return redirect(url_for('index'))
def _require_admin():
    if 'admin_id' not in session:
        return None
    return Trainer.query.get(session['admin_id'])

def _require_trainer():
    if 'trainer_id' not in session:
        return None
    return Trainer.query.get(session['trainer_id'])

# Função auxiliar para as rotas do admin (Pagamentos e Carrossel)
def _require_super_admin():
    if 'admin_id' not in session:
        abort(403)
    t = Trainer.query.get(session['admin_id'])
    if not t or not t.is_admin:
        abort(403)
    return t


@app.route('/admin/dashboard')
def admin_dashboard():
    t = _require_admin()  # Vamos criar esta função abaixo
    if not t: return redirect(url_for('admin_login'))

    stats = _trainer_global_stats(t)  # Reutiliza a função de estatísticas que já tinhas
    return render_template('admin_dashboard.html', admin=t, stats=stats)


@app.route('/formador/logout')
@limiter.limit("10 per minute; 40 per hour", methods=["POST"])
def trainer_logout():
    session.pop('trainer_id', None)
    flash('Sessão de formador terminada.', 'success')
    return redirect(url_for('index'))


def _require_trainer():
    if 'trainer_id' not in session:
        return None
    return Trainer.query.get(session['trainer_id'])


@app.route('/formador/dashboard')
def trainer_dashboard():
    t = _require_trainer()
    if not t:
        return redirect(url_for('trainer_login'))
    courses = Course.query.filter_by(trainer_id=t.id).all()
    return render_template('trainer_dashboard.html', trainer=t, courses=courses)


@app.route('/formador/curso/novo', methods=['GET', 'POST'])
def course_new():
    t = _require_trainer()
    if not t: return redirect(url_for('trainer_login'))

    if request.method == 'POST':
        title = request.form['title'].strip()
        desc = request.form['description'].strip()
        cat = request.form.get('category', 'Geral').strip() or 'Geral'
        code = request.form['code'].strip().upper()

        if Course.query.filter_by(code=code).first():
            flash('Código de curso já em uso.', 'error')
            return redirect(url_for('course_new'))

        cover_file = request.files.get('cover')
        cover_filename = None
        cover_file = request.files.get('cover')
        cover_url = _upload_to_cloudinary(cover_file, folder="covers")

        c = Course(..., cover_image=cover_url)  # Agora guarda o URL, não o nome do ficheiro

        if cover_file and cover_file.filename != '':
            covers_dir = os.path.join(app.config['UPLOAD_FOLDER'], 'covers')
            os.makedirs(covers_dir, exist_ok=True)

            ext = cover_file.filename.rsplit('.', 1)[1].lower()
            if ext in ['jpg', 'jpeg', 'png', 'webp']:
                cover_filename = f"cover_{code}_{int(datetime.utcnow().timestamp())}.{ext}"
                cover_file.save(os.path.join(covers_dir, cover_filename))
            else:
                flash('Formato de imagem inválido. Usa JPG, PNG ou WEBP.', 'error')
                return redirect(url_for('course_new'))

        c = Course(title=title, description=desc, code=code, category=cat,
                   cover_image=cover_filename, trainer_id=t.id)
        db.session.add(c)
        db.session.commit()
        flash('Curso criado com sucesso!', 'success')
        return redirect(url_for('course_manage', course_id=c.id))

    return render_template('course_form.html')


@app.route('/formador/curso/<int:course_id>/apagar', methods=['POST'])
def delete_course(course_id):
    t = _require_trainer()
    if not t: return redirect(url_for('trainer_login'))

    c = Course.query.get_or_404(course_id)
    if c.trainer_id != t.id:
        abort(403)

    # Apaga a imagem de capa do disco
    if c.cover_image:
        try:
            os.remove(os.path.join(app.config['UPLOAD_FOLDER'], 'covers', c.cover_image))
        except OSError:
            pass

    db.session.delete(c)
    db.session.commit()
    flash('Curso apagado com sucesso.', 'success')
    return redirect(url_for('trainer_dashboard'))


@app.errorhandler(429)
def ratelimit_handler(e):
    flash('Demasiadas tentativas. Aguarda alguns minutos.', 'error')
    return redirect(request.referrer or url_for('index')), 429


@app.route('/formador/curso/<int:course_id>')
def course_manage(course_id):
    t = _require_trainer()
    if not t: return redirect(url_for('trainer_login'))
    c = Course.query.get_or_404(course_id)
    if c.trainer_id != t.id: abort(403)

    modules = sorted(c.modules, key=lambda m: m.order)
    doubts = (Doubt.query.join(Enrollment, Doubt.enrollment_id == Enrollment.id)
              .filter(Enrollment.course_id == c.id).order_by(Doubt.created_at.desc()).all())

    # NOVO: Lista de formandos inscritos
    enrollments = Enrollment.query.filter_by(course_id=c.id).order_by(Enrollment.created_at.desc()).all()

    return render_template('course_manage.html', course=c, modules=modules,
                           doubts=doubts, material_types=MATERIAL_TYPES, enrollments=enrollments)


@app.route('/formador/curso/<int:course_id>/modulo', methods=['POST'])
def add_module(course_id):
    t = _require_trainer()
    if not t:
        return redirect(url_for('trainer_login'))
    c = Course.query.get_or_404(course_id)
    if c.trainer_id != t.id:
        abort(403)
    m = Module(course_id=c.id,
               title=request.form['title'].strip(),
               order=int(request.form.get('order') or (len(c.modules) + 1)))
    db.session.add(m)
    db.session.commit()
    flash('Módulo adicionado.', 'success')
    return redirect(url_for('course_manage', course_id=c.id))


@app.route('/formador/modulo/<int:module_id>/material', methods=['POST'])
def add_material(module_id):
    t = _require_trainer()
    if not t: return redirect(url_for('trainer_login'))
    m = Module.query.get_or_404(module_id)
    if m.course.trainer_id != t.id: abort(403)

    title = request.form['title'].strip()
    mtype = request.form.get('type', 'text')
    content, file_path = None, None

    # Processamento do ficheiro (igual ao que já tinhas)
    if mtype == 'text':
        content = request.form.get('content', '').strip()
    else:
        f = request.files.get('file')
        if f and f.filename and allowed_file(f.filename, mtype):
            fn = f"m{module_id}_{int(datetime.utcnow().timestamp())}_{secure_filename(f.filename)}"
            f.save(os.path.join(app.config['UPLOAD_FOLDER'], fn))
            file_path = fn

    # NOVO: Agendamento
    publish_at_str = request.form.get('publish_at')
    publish_at = None
    if publish_at_str:
        # Converte "2026-12-15T14:30" para objeto datetime
        publish_at = datetime.strptime(publish_at_str, '%Y-%m-%dT%H:%M')

    # NOVO: Restrição de Alunos
    is_restricted = bool(request.form.get('is_restricted'))
    restricted_student_ids = request.form.getlist('restricted_students')

    mat = Material(module_id=m.id, title=title, type=mtype, content=content,
                   file_path=file_path, publish_at=publish_at, is_restricted=is_restricted)
    db.session.add(mat)
    db.session.flush()  # Gera o ID do material antes do commit

    # Guarda os alunos autorizados
    if is_restricted and restricted_student_ids:
        for enr_id in restricted_student_ids:
            db.session.add(MaterialAccess(material_id=mat.id, enrollment_id=int(enr_id)))

    db.session.commit()
    flash('Material publicado/agendado com sucesso!', 'success')
    return redirect(url_for('course_manage', course_id=m.course_id))


@app.route('/sala/<int:enrollment_id>')
def student_room(enrollment_id):
    e = _require_own_student(enrollment_id)
    if not e: return redirect(url_for('student_login'))

    now = datetime.utcnow()
    modules = sorted(e.course.modules, key=lambda m: m.order)

    # Filtra materiais: O aluno só vê o que já foi publicado e a que tem acesso
    allowed_materials = []
    for m in modules:
        m_visible_materials = []
        for mat in m.materials:
            # 1. Verifica a data (se for None, é público imediatamente)
            time_ok = (mat.publish_at is None) or (mat.publish_at <= now)
            # 2. Verifica a restrição
            access_ok = True
            if mat.is_restricted:
                allowed_ids = [acc.enrollment_id for acc in MaterialAccess.query.filter_by(material_id=mat.id).all()]
                access_ok = e.id in allowed_ids

            if time_ok and access_ok:
                m_visible_materials.append(mat)

        # Associa temporariamente a lista filtrada para o template usar
        m.visible_materials = m_visible_materials
        allowed_materials.extend(m_visible_materials)

    viewed_ids = {v.material_id for v in e.views}
    total_materials = len(allowed_materials)
    viewed_count = sum(1 for mat in allowed_materials if mat.id in viewed_ids)
    progress = round(viewed_count / total_materials * 100) if total_materials else 0
    today_materials = [mat for mat in allowed_materials if mat.is_today]

    results = {r.module_id: r for r in e.results}

    return render_template('student_room.html', enrollment=e, modules=modules, results=results,
                           viewed_ids=viewed_ids, progress=progress, viewed_count=viewed_count,
                           total_materials=total_materials, today_materials=today_materials)


@app.route('/formador/material/<int:material_id>/toggle-today', methods=['POST'])
def toggle_today(material_id):
    t = _require_trainer()
    if not t:
        return redirect(url_for('trainer_login'))
    mat = Material.query.get_or_404(material_id)
    if mat.module.course.trainer_id != t.id:
        abort(403)
    if not mat.is_today:
        for other in mat.module.materials:
            other.is_today = False
        mat.is_today = True
        flash('Marcado como Aula de Hoje.', 'success')
    else:
        mat.is_today = False
        flash('Destaque removido.', 'success')
    db.session.commit()
    return redirect(url_for('course_manage', course_id=mat.module.course_id))


@app.route('/formador/material/<int:material_id>/apagar', methods=['POST'])
def delete_material(material_id):
    t = _require_trainer()
    if not t:
        return redirect(url_for('trainer_login'))
    mat = Material.query.get_or_404(material_id)
    if mat.module.course.trainer_id != t.id:
        abort(403)
    course_id = mat.module.course_id
    if mat.file_path:
        try:
            os.remove(os.path.join(app.config['UPLOAD_FOLDER'], mat.file_path))
        except OSError:
            pass
    db.session.delete(mat)
    db.session.commit()
    flash('Material apagado.', 'success')
    return redirect(url_for('course_manage', course_id=course_id))


@app.route('/formador/modulo/<int:module_id>/questao', methods=['POST'])
def add_question(module_id):
    t = _require_trainer()
    if not t:
        return redirect(url_for('trainer_login'))
    m = Module.query.get_or_404(module_id)
    if m.course.trainer_id != t.id:
        abort(403)
    q = Question(module_id=m.id,
                 text=request.form['text'],
                 option_a=request.form['option_a'],
                 option_b=request.form['option_b'],
                 option_c=request.form.get('option_c'),
                 option_d=request.form.get('option_d'),
                 correct=request.form['correct'].lower())
    db.session.add(q)
    db.session.commit()
    flash('Questão adicionada à avaliação.', 'success')
    return redirect(url_for('course_manage', course_id=m.course_id))

@app.route('/formador/duvida/<int:doubt_id>/responder', methods=['POST'])
def answer_doubt(doubt_id):
    t = _require_trainer()
    if not t:
        return redirect(url_for('trainer_login'))
    d = Doubt.query.get_or_404(doubt_id)
    if d.enrollment.course.trainer_id != t.id:
        abort(403)
    d.answer = request.form['answer'].strip()
    d.answered_at = datetime.utcnow()
    d.is_read_by_trainer = True
    d.is_read_by_student = False
    db.session.commit()
    flash('Resposta enviada ao formando.', 'success')
    return redirect(request.referrer or
                    url_for('course_manage', course_id=d.enrollment.course_id))


@app.route('/formador/duvida/<int:doubt_id>/resolvida', methods=['POST'])
def doubt_resolve_trainer(doubt_id):
    t = _require_trainer()
    if not t:
        return redirect(url_for('trainer_login'))
    d = Doubt.query.get_or_404(doubt_id)
    if d.enrollment.course.trainer_id != t.id:
        abort(403)
    d.resolved = True
    db.session.commit()
    return redirect(request.referrer or url_for('index'))


# ---- Sala do formando: página dedicada de dúvidas ----
@app.route('/sala/<int:enrollment_id>/duvidas')
def student_doubts(enrollment_id):
    e = _require_own_student(enrollment_id)
    if not e:
        return redirect(url_for('student_login'))

    # marcar todas as respostas como lidas ao abrir a página
    Doubt.query.filter_by(enrollment_id=e.id, is_read_by_student=False).update(
        {'is_read_by_student': True})
    db.session.commit()

    filtro = request.args.get('estado', 'todas')
    q = e.doubts
    if filtro == 'pendentes':
        q = [d for d in q if d.answer is None]
    elif filtro == 'respondidas':
        q = [d for d in q if d.answer is not None and not d.resolved]
    elif filtro == 'resolvidas':
        q = [d for d in q if d.resolved]
    q = sorted(q, key=lambda d: d.created_at, reverse=True)

    modules = sorted(e.course.modules, key=lambda m: m.order)
    return render_template('student_doubts.html', enrollment=e, doubts=q,
                           modules=modules, filtro=filtro)


@app.route('/sala/<int:enrollment_id>/duvida/<int:doubt_id>/resolver', methods=['POST'])
def doubt_mark_resolved(enrollment_id, doubt_id):
    e = _require_own_student(enrollment_id)
    if not e:
        return redirect(url_for('student_login'))
    d = Doubt.query.get_or_404(doubt_id)
    if d.enrollment_id != e.id:
        abort(403)
    d.resolved = True
    db.session.commit()
    flash('Dúvida marcada como resolvida.', 'success')
    return redirect(url_for('student_doubts', enrollment_id=e.id))


# ---- Formador: página dedicada de dúvidas ----
@app.route('/formador/curso/<int:course_id>/duvidas')
def trainer_doubts(course_id):
    t = _require_trainer()
    if not t:
        return redirect(url_for('trainer_login'))
    c = Course.query.get_or_404(course_id)
    if c.trainer_id != t.id:
        abort(403)

    # marcar todas como lidas (o formador abriu a página)
    (Doubt.query
     .join(Enrollment, Doubt.enrollment_id == Enrollment.id)
     .filter(Enrollment.course_id == c.id, Doubt.is_read_by_trainer.is_(False))
     .update({'is_read_by_trainer': True}))
    db.session.commit()

    filtro = request.args.get('estado', 'pendentes')
    q = (Doubt.query
         .join(Enrollment, Doubt.enrollment_id == Enrollment.id)
         .filter(Enrollment.course_id == c.id))

    if filtro == 'pendentes':
        q = q.filter(Doubt.answer.is_(None))
    elif filtro == 'respondidas':
        q = q.filter(Doubt.answer.isnot(None), Doubt.resolved.is_(False))
    elif filtro == 'resolvidas':
        q = q.filter(Doubt.resolved.is_(True))

    doubts = q.order_by(Doubt.created_at.desc()).all()
    return render_template('trainer_doubts.html', course=c, doubts=doubts,
                           filtro=filtro)

# ============================ AVALIAÇÃO (módulo 4, mantida) ============================
@app.route('/sala/<int:enrollment_id>/exame/<int:module_id>', methods=['GET', 'POST'])
def exam(enrollment_id, module_id):
    e = _require_own_student(enrollment_id)
    if not e:
        return redirect(url_for('student_login'))
    m = Module.query.get_or_404(module_id)
    if m.course_id != e.course_id:
        abort(400)

    questions = list(m.questions)
    if not questions:
        flash('Este módulo ainda não tem avaliação.', 'error')
        return redirect(url_for('student_room', enrollment_id=e.id))

    attempts = Result.query.filter_by(enrollment_id=e.id, module_id=m.id).count()
    if attempts > 0 and not m.allow_retake:
        flash('Já realizaste esta avaliação e não é permitido repetir.', 'error')
        return redirect(url_for('student_room', enrollment_id=e.id))

    if request.method == 'POST':
        answers = {}
        score = 0
        for q in questions:
            picked = request.form.get(f'q{q.id}')
            if picked:
                answers[str(q.id)] = picked
                if picked == q.correct:
                    score += 1
        total = len(questions)

        r = Result(enrollment_id=e.id, module_id=m.id, attempt=attempts + 1,
                   score=score, total=total, answers_json=json.dumps(answers))
        db.session.add(r)
        db.session.commit()
        return redirect(url_for('exam_result', result_id=r.id))

    # se shuffle ativo, embaralha para apresentação
    display = questions[:]
    if m.shuffle_questions:
        random.shuffle(display)

    return render_template('exam.html', enrollment=e, module=m,
                           questions=display, attempts=attempts)


@app.route('/sala/<int:enrollment_id>/resultado/<int:result_id>')
def exam_result(result_id, enrollment_id):
    e = _require_own_student(enrollment_id)
    if not e:
        return redirect(url_for('student_login'))
    r = Result.query.get_or_404(result_id)
    if r.enrollment_id != e.id:
        abort(403)
    m = Module.query.get_or_404(r.module_id)
    answers = json.loads(r.answers_json or '{}')
    nota = round(r.score / r.total * 20, 1) if r.total else 0
    passed = nota >= m.passing_grade
    # detalhe questão a questão
    details = []
    for q in m.questions:
        picked = answers.get(str(q.id))
        details.append({'q': q, 'picked': picked, 'correct': picked == q.correct})
    return render_template('exam_result.html', enrollment=e, module=m,
                           result=r, nota=nota, passed=passed,
                           details=details, answers=answers)


# ---- Configuração da avaliação (formador) ----
@app.route('/formador/modulo/<int:module_id>/avaliacao', methods=['GET', 'POST'])
def exam_config(module_id):
    t = _require_trainer()
    if not t:
        return redirect(url_for('trainer_login'))
    m = Module.query.get_or_404(module_id)
    if m.course.trainer_id != t.id:
        abort(403)

    if request.method == 'POST':
        m.passing_grade = max(0, min(20, int(request.form.get('passing_grade') or 10)))
        m.allow_retake = bool(request.form.get('allow_retake'))
        m.shuffle_questions = bool(request.form.get('shuffle_questions'))
        tmin = request.form.get('time_limit_minutes', '').strip()
        m.time_limit_minutes = int(tmin) if tmin.isdigit() and int(tmin) > 0 else None
        db.session.commit()
        flash('Configuração da avaliação guardada.', 'success')
        return redirect(url_for('exam_config', module_id=m.id))

    stats = _result_stats(m)
    return render_template('exam_config.html', module=m,
                           course=m.course, stats=stats)


@app.route('/formador/questao/<int:qid>/apagar', methods=['POST'])
def delete_question(qid):
    t = _require_trainer()
    if not t:
        return redirect(url_for('trainer_login'))
    q = Question.query.get_or_404(qid)
    if q.module.course.trainer_id != t.id:
        abort(403)
    mid = q.module_id
    db.session.delete(q)
    db.session.commit()
    flash('Questão apagada.', 'success')
    return redirect(url_for('exam_config', module_id=mid))


@app.route('/formador/modulo/<int:module_id>/estatisticas')
def exam_stats(module_id):
    t = _require_trainer()
    if not t:
        return redirect(url_for('trainer_login'))
    m = Module.query.get_or_404(module_id)
    if m.course.trainer_id != t.id:
        abort(403)
    stats = _result_stats(m)
    return render_template('exam_stats.html', module=m, course=m.course, stats=stats)

# ============================ CERTIFICADO PDF ============================
@app.route('/sala/<int:enrollment_id>/certificado')
def certificate_view(enrollment_id):
    e = _require_own_student(enrollment_id)
    if not e:
        return redirect(url_for('student_login'))

    # Recebe os 3 valores da função
    exam_passed, details, payment_approved = _certificate_eligibility(e)

    # O formando só está elegível se passou nos exames E o pagamento foi aprovado
    eligible = exam_passed and payment_approved
    cert = Certificate.query.filter_by(enrollment_id=e.id).first()

    return render_template('certificate.html', enrollment=e, eligible=eligible,
                           details=details, payment_approved=payment_approved, cert=cert)
@app.route('/sala/<int:enrollment_id>/certificado/pdf')
def certificate_pdf(enrollment_id):
    e = _require_own_student(enrollment_id)
    # ... verificações de elegibilidade e pagamento ...

    cert = Certificate.query.filter_by(enrollment_id=e.id).first()
    if not cert:
        cert = Certificate(enrollment_id=e.id, course_id=e.course_id, code=f"CERT-{e.course.code}-{e.id}-{secrets.token_hex(3).upper()}")
        db.session.add(cert)
        db.session.flush()
        cert.signature_hash = _cert_signature(e, cert)
        db.session.commit()

        # DISPARAR EMAIL DE CERTIFICADO
        if e.email:
            verify_url = url_for('certificate_verify', code=cert.code, _external=True)
            corpo = f"""
            <h2>Parabéns, {e.full_name}!</h2>
            <p>Concluíste o curso <strong>{e.course.title}</strong> com aproveitamento.</p>
            <p>O teu certificado já está disponível. Podes descarregá-lo na tua área de formando.</p>
            <p>Podes também verificar a autenticidade do teu certificado através deste link:</p>
            <a href="{verify_url}" style="background:#2563eb; color:white; padding:10px 20px; text-decoration:none; border-radius:5px;">Verificar Certificado</a>
            <br><br>
            <p>Equipa AcademyInfotec</p>
            """
            _enviar_email("O teu Certificado está pronto! - AcademyInfotec", e.email, corpo)

    base_url = request.host_url.rstrip('/')
    pdf = _generate_certificate_pdf(e, cert, base_url)
    return send_file(pdf, mimetype='application/pdf', as_attachment=True, download_name=f'certificado_{e.course.code}.pdf')

@app.route('/certificado/<code>')
def certificate_verify(code):
    cert = Certificate.query.filter_by(code=code).first()
    if not cert:
        return render_template('certificate_verify.html',
                               valid=False, sig_valid=False, cert=None)
    expected = _cert_signature(cert.enrollment, cert)
    sig_valid = (cert.signature_hash == expected)
    return render_template('certificate_verify.html',
                           valid=True, sig_valid=sig_valid,
                           cert=cert, enrollment=cert.enrollment)

# ============================ FÓRUM DE TURMA ============================
@app.route('/curso/<int:course_id>/forum')
def forum(course_id):
    course = Course.query.get_or_404(course_id)
    access = _forum_access(course)
    if not access:
        flash('Entra com o teu B.I. ou como formador para aceder ao fórum.', 'error')
        return redirect(url_for('index'))

    posts = (ForumPost.query
             .filter_by(course_id=course.id)
             .order_by(ForumPost.is_pinned.desc(),
                       ForumPost.created_at.desc()).all())
    role, user = access
    return render_template('forum.html', course=course, posts=posts,
                           role=role, user=user)


@app.route('/curso/<int:course_id>/forum/novo', methods=['GET', 'POST'])
def forum_new(course_id):
    course = Course.query.get_or_404(course_id)
    access = _forum_access(course)
    if not access:
        return redirect(url_for('index'))
    role, user = access

    if role != 'student':
        flash('Só os formandos do curso podem criar tópicos no fórum.', 'error')
        return redirect(url_for('forum', course_id=course.id))

    if request.method == 'POST':
        title = request.form.get('title', '').strip()
        text = request.form.get('text', '').strip()
        if not title or not text:
            flash('Preenche o título e o conteúdo.', 'error')
        else:
            p = ForumPost(course_id=course.id, enrollment_id=user.id,
                          title=title, text=text)
            db.session.add(p)
            db.session.commit()
            flash('Tópico publicado no fórum!', 'success')
            return redirect(url_for('forum_post', course_id=course.id, post_id=p.id))
    return render_template('forum_new.html', course=course, enrollment=user)


@app.route('/curso/<int:course_id>/forum/<int:post_id>', methods=['GET', 'POST'])
def forum_post(course_id, post_id):
    course = Course.query.get_or_404(course_id)
    access = _forum_access(course)
    if not access:
        return redirect(url_for('index'))
    role, user = access

    post = ForumPost.query.get_or_404(post_id)
    if post.course_id != course.id:
        abort(404)

    if request.method == 'POST':
        text = request.form.get('text', '').strip()
        if text:
            reply = ForumReply(post_id=post.id, text=text)
            if role == 'student':
                reply.enrollment_id = user.id
            else:
                reply.trainer_id = user.id
            db.session.add(reply)
            db.session.commit()
            flash('Resposta publicada.', 'success')
        return redirect(url_for('forum_post', course_id=course.id, post_id=post.id))

    return render_template('forum_post.html', course=course, post=post,
                           role=role, user=user)
def _generate_qr_png(url):
    img = qrcode.make(url)
    buf = BytesIO()
    img.save(buf, format='PNG')
    buf.seek(0)
    return buf


def _cert_signature(enrollment, cert):
    data = (f"{enrollment.bi}|{enrollment.full_name}|"
            f"{cert.code}|{cert.issued_at.isoformat()}")
    return hashlib.sha256(data.encode()).hexdigest()


@app.route('/curso/<int:course_id>/forum/<int:post_id>/fixar', methods=['POST'])
def forum_pin(course_id, post_id):
    course = Course.query.get_or_404(course_id)
    access = _forum_access(course)
    if not access or access[0] != 'trainer':
        abort(403)
    post = ForumPost.query.get_or_404(post_id)
    if post.course_id != course.id:
        abort(404)
    post.is_pinned = not post.is_pinned
    db.session.commit()
    flash('Estado do tópico alterado.', 'success')
    return redirect(url_for('forum_post', course_id=course.id, post_id=post.id))


@app.route('/curso/<int:course_id>/forum/<int:post_id>/apagar', methods=['POST'])
def forum_delete(course_id, post_id):
    course = Course.query.get_or_404(course_id)
    access = _forum_access(course)
    if not access:
        abort(403)
    role, user = access
    post = ForumPost.query.get_or_404(post_id)
    if post.course_id != course.id:
        abort(404)
    if role == 'student' and post.enrollment_id != user.id:
        abort(403)
    db.session.delete(post)
    db.session.commit()
    flash('Tópico apagado.', 'success')
    return redirect(url_for('forum', course_id=course.id))


# ============================ DASHBOARD GLOBAL ============================
@app.route('/formador/estatisticas')
def trainer_stats():
    t = _require_trainer()
    if not t:
        return redirect(url_for('trainer_login'))
    stats = _trainer_global_stats(t)
    return render_template('trainer_stats.html', trainer=t, **stats)



def _generate_certificate_pdf(enrollment, cert, base_url):
    buf = BytesIO()
    c = pdf_canvas.Canvas(buf, pagesize=landscape(A4))
    w, h = landscape(A4)

    # molduras
    c.setStrokeColor(HexColor('#1e3a8a'))
    c.setLineWidth(6); c.rect(1*cm, 1*cm, w-2*cm, h-2*cm)
    c.setLineWidth(1.5); c.rect(1.4*cm, 1.4*cm, w-2.8*cm, h-2.8*cm)

    # cabeçalho
    c.setFillColor(HexColor('#1e3a8a'))
    c.setFont('Helvetica-Bold', 44)
    c.drawCentredString(w/2, h-4*cm, 'CERTIFICADO')
    c.setFillColor(HexColor('#6b7280'))
    c.setFont('Helvetica-Oblique', 15)
    c.drawCentredString(w/2, h-5*cm, 'de Conclusão de Curso')

    # corpo
    c.setFillColor(HexColor('#1f2431'))
    c.setFont('Helvetica', 15)
    c.drawCentredString(w/2, h-7.5*cm, 'Certificamos que')
    c.setFillColor(HexColor('#1e3a8a'))
    c.setFont('Helvetica-Bold', 30)
    c.drawCentredString(w/2, h-9.5*cm, enrollment.full_name)
    c.setFillColor(HexColor('#1f2431'))
    c.setFont('Helvetica', 13)
    c.drawCentredString(w/2, h-11*cm, f'B.I.: {enrollment.bi}')
    c.drawCentredString(w/2, h-12*cm, 'concluiu com aproveitamento o curso')
    c.setFillColor(HexColor('#1e3a8a'))
    c.setFont('Helvetica-Bold', 24)
    c.drawCentredString(w/2, h-13.7*cm, enrollment.course.title)
    c.setFillColor(HexColor('#6b7280'))
    c.setFont('Helvetica', 12)
    c.drawCentredString(w/2, h-15.5*cm,
                        f'Formador responsável: {enrollment.course.trainer.name}')
    c.drawCentredString(w/2, h-16.3*cm,
                        f'Emitido em: {cert.issued_at.strftime("%d/%m/%Y")}')
    c.drawCentredString(w/2, h-17.1*cm, f'Código: {cert.code}')

    # linha de assinatura
    c.setStrokeColor(HexColor('#1f2431'))
    c.setLineWidth(1)
    c.line(w/2 - 5*cm, h-19*cm, w/2 + 5*cm, h-19*cm)
    c.setFont('Helvetica', 11)
    c.drawCentredString(w/2, h-19.6*cm, 'Assinatura do Formador')

    # QR code (canto inferior direito)
    verify_url = f"{base_url}/certificado/{cert.code}"
    qr_buf = _generate_qr_png(verify_url)
    qr_size = 3.2 * cm
    qr_x, qr_y = w - 4.5*cm, 2.2*cm
    c.drawImage(ImageReader(qr_buf), qr_x, qr_y, width=qr_size, height=qr_size)
    c.setFont('Helvetica', 8)
    c.setFillColor(HexColor('#6b7280'))
    c.drawCentredString(qr_x + qr_size/2, qr_y - 0.4*cm, 'Verificar autenticidade')

    # Assinatura digital (canto inferior esquerdo)
    c.setFillColor(HexColor('#1f2431'))
    c.setFont('Helvetica-Bold', 9)
    c.drawString(2*cm, 2.8*cm, 'Assinatura digital (SHA-256):')
    c.setFont('Courier', 7)
    c.setFillColor(HexColor('#6b7280'))
    sig = cert.signature_hash or ''
    c.drawString(2*cm, 2.4*cm, sig[:32])
    c.drawString(2*cm, 2.1*cm, sig[32:64] if len(sig) > 32 else '')
    c.drawString(2*cm, 1.8*cm, sig[64:]  if len(sig) > 64 else '')

    c.save()
    buf.seek(0)
    return buf

@app.route('/sw.js')
def service_worker():
    resp = send_file(os.path.join(BASE_DIR, 'static', 'sw.js'),
                     mimetype='application/javascript')
    resp.headers['Service-Worker-Allowed'] = '/'
    return resp


# --- ROTAS DO FORMANDO: UPLOAD DE DOCUMENTOS ---
@app.route('/sala/<int:enrollment_id>/documentos', methods=['POST'])
def upload_documents(enrollment_id):
    e = _require_own_student(enrollment_id)
    if not e: return redirect(url_for('student_login'))

    doc_type = request.form.get('doc_type')  # 'bi' ou 'certificado'
    file = request.files.get('file')

    if file and file.filename:
        ext = file.filename.rsplit('.', 1)[1].lower()
        if ext in ['pdf', 'jpg', 'jpeg', 'png']:
            docs_dir = os.path.join(app.config['UPLOAD_FOLDER'], 'documents')
            os.makedirs(docs_dir, exist_ok=True)
            filename = f"{doc_type}_{e.id}_{int(datetime.utcnow().timestamp())}.{ext}"
            file.save(os.path.join(docs_dir, filename))

            if doc_type == 'bi':
                e.bi_doc_path = filename
            elif doc_type == 'certificado':
                e.cert_doc_path = filename
            db.session.commit()
            flash('Documento anexado com sucesso!', 'success')
        else:
            flash('Formato inválido. Usa PDF ou Imagem.', 'error')

    return redirect(url_for('student_room', enrollment_id=e.id))


# --- ROTAS DO FORMANDO: PAGAMENTO ---
@app.route('/sala/<int:enrollment_id>/pagamento', methods=['POST'])
def upload_payment(enrollment_id):
    e = _require_own_student(enrollment_id)
    if not e: return redirect(url_for('student_login'))

    file = request.files.get('receipt')
    if file and file.filename:
        ext = file.filename.rsplit('.', 1)[1].lower()
        if ext in ['pdf', 'jpg', 'jpeg', 'png']:
            docs_dir = os.path.join(app.config['UPLOAD_FOLDER'], 'payments')
            os.makedirs(docs_dir, exist_ok=True)
            filename = f"recibo_{e.id}_{int(datetime.utcnow().timestamp())}.{ext}"
            file.save(os.path.join(docs_dir, filename))

            # Se já tinha um pagamento pendente/rejeitado, apaga o antigo
            old_payment = Payment.query.filter_by(enrollment_id=e.id).first()
            if old_payment:
                db.session.delete(old_payment)
                db.session.commit()

            p = Payment(enrollment_id=e.id, receipt_path=filename, status='pending')
            db.session.add(p)
            db.session.commit()
            flash('Comprovativo enviado! A aguardar validação do Administrador.', 'success')
        else:
            flash('Formato inválido.', 'error')

    return redirect(url_for('student_room', enrollment_id=e.id))


# --- ROTAS DO SUPER ADMIN: VALIDAR PAGAMENTOS ---
@app.route('/admin/pagamentos')
def admin_payments():
    t = _require_super_admin()
    if not t or not t.is_admin: abort(403)  # SÓ O SUPER ADMIN PODE ENTRAR AQUI

    payments = Payment.query.filter_by(status='pending').order_by(Payment.created_at.desc()).all()
    return render_template('admin_payments.html', trainer=t, payments=payments)


@app.route('/admin/pagamentos/<int:pay_id>/<action>', methods=['POST'])
def admin_approve_payment(pay_id, action):
    t = _require_super_admin()
    if not t or not t.is_admin: abort(403)

    p = Payment.query.get_or_404(pay_id)
    if action == 'aprovar':
        p.status = 'approved'
        flash(f'Pagamento de {p.enrollment.full_name} Aprovado!', 'success')
    elif action == 'rejeitar':
        p.status = 'rejected'
        flash(f'Pagamento de {p.enrollment.full_name} Rejeitado.', 'error')

    db.session.commit()
    return redirect(url_for('admin_payments'))


# ============================ SEED ============================
def seed():
    db.create_all()
    admin = Trainer.query.filter_by(email='admin@cursos.com').first()
    if not admin:
        admin = Trainer(name='Administrador',
                        email='admin@cursos.com',
                        password=generate_password_hash('admin123'),
                        is_admin=True)
        db.session.add(admin)
        db.session.commit()

    if Course.query.count() == 0:
        c = Course(title='Informática Básica',
                   description='Curso introdutório de informática e produtividade.',
                   category='Informática',
                   code='INF001', trainer_id=admin.id)
        db.session.add(c)
        db.session.commit()
        m1 = Module(course_id=c.id, title='Módulo 1 — Introdução ao Computador', order=1)
        db.session.add(m1)
        db.session.commit()
        db.session.add(Material(module_id=m1.id, title='O que é um computador?',
                                type='text', is_today=True, order=1,
                                description='Aula de hoje',
                                content='Um computador é uma máquina capaz de '
                                        'receber, processar e devolver dados. '
                                        'É composto por hardware e software.'))
        db.session.add(Question(module_id=m1.id, text='O que significa CPU?',
                                option_a='Central Processing Unit',
                                option_b='Computer Personal Unit',
                                option_c='Central Program User',
                                option_d='Nenhuma das anteriores', correct='a'))
        db.session.commit()
        m1.passing_grade = 10
        m1.allow_retake = True
        m1.shuffle_questions = False
        db.session.commit()
def init_app():
    """Cria tabelas e cria admin se necessário (idempotente)."""
    with app.app_context():
        seed()

# Executar sempre que o módulo é importado pelo Gunicorn
init_app()

if __name__ == '__main__':
    app.run(debug=True)


