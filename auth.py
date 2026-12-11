"""Cuentas, sesiones y credenciales para el simulador."""

from datetime import datetime, timedelta, timezone
import hashlib
import os
import re
import secrets
import uuid
from urllib.parse import unquote, urlsplit

from flask import (
    Blueprint,
    abort,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from flask_login import (
    AnonymousUserMixin,
    LoginManager,
    UserMixin,
    current_user,
    login_required,
    login_user,
    logout_user,
)

from flask_wtf.csrf import CSRFError, CSRFProtect
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import (
    check_password_hash,
    generate_password_hash,
)


class User(UserMixin):
    def __init__(self, document):
        self.id = str(document["_id"])
        self.nombre = document["nombre"]
        self.email = document["email"]
        self.has_token = bool(
            document.get("api_token_hash")
        )


def init_auth(app, database):
    secret = os.environ.get("SECRET_KEY", "")

    if len(secret) < 32:
        raise RuntimeError(
            "Configura SECRET_KEY con al menos "
            "32 caracteres antes de iniciar el servicio."
        )

    app.config.update(
        SECRET_KEY=secret,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=(
            os.environ.get("COOKIE_SECURE", "1") != "0"
        ),
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
        WTF_CSRF_CHECK_DEFAULT=False,
        WTF_CSRF_TIME_LIMIT=7200,
        MAX_CONTENT_LENGTH=1024 * 1024,
    )

    if os.environ.get("TRUST_PROXY") == "1":
        app.wsgi_app = ProxyFix(
            app.wsgi_app,
            x_for=1,
            x_proto=1,
        )

    manager = LoginManager(app)
    manager.login_view = "auth.login"
    manager.login_message = (
        "Inicia sesión para abrir tu espacio de trabajo."
    )

    csrf = CSRFProtect(app)
    auth = Blueprint("auth", __name__)

    initialized = False

    dummy_hash = generate_password_hash(
        secrets.token_urlsafe(32)
    )

    def ensure_indexes():
        nonlocal initialized

        if initialized:
            return

        database["usuarios"].create_index(
            "email",
            unique=True,
        )

        database["usuarios"].create_index(
            "api_token_hash",
            unique=True,
            sparse=True,
        )

        database["auth_intentos"].create_index(
            "expires_at",
            expireAfterSeconds=0,
        )

        database["ranchos"].create_index(
            [("ubicacion", "2dsphere")]
        )

        for name, identifier in (
            ("vacas", "vaca_id"),
            ("collares", "collar_id"),
        ):
            database[name].create_index(
                [
                    ("owner_id", 1),
                    (identifier, 1),
                ],
                unique=True,
                partialFilterExpression={
                    "owner_id": {
                        "$type": "string"
                    }
                },
                name=f"cuenta_{identifier}_unico",
            )

        for name in (
            "alertas",
            "pesajes",
            "ranchos",
        ):
            database[name].create_index("owner_id")

        database["mediciones"].create_index(
            [
                ("metadata.owner_id", 1),
                ("metadata.vaca_id", 1),
                ("timestamp", -1),
            ]
        )

        initialized = True

    app.extensions["ganado_ensure_indexes"] = ensure_indexes

    @manager.user_loader
    def load_user(user_id):
        if (
            not isinstance(user_id, str)
            or not re.fullmatch(
                r"[a-f0-9]{32}",
                user_id,
            )
        ):
            return None

        row = database["usuarios"].find_one(
            {"_id": user_id}
        )

        return User(row) if row else None

    def is_api():
        return request.path.startswith(
            ("/api/", "/demo/api/")
        )

    @manager.unauthorized_handler
    def unauthorized():
        if is_api():
            return jsonify(
                error="Inicia sesión para continuar."
            ), 401

        return redirect(
            url_for(
                "auth.login",
                next=request.path,
            )
        )

    def safe_next(value):
        if not value:
            return url_for("dashboard")

        decoded = unquote(value)

        try:
            parsed = urlsplit(decoded)
        except ValueError:
            return url_for("dashboard")

        if (
            parsed.scheme
            or parsed.netloc
            or not decoded.startswith("/")
            or decoded.startswith("//")
            or "\\" in decoded
            or any(
                ord(char) < 32
                for char in decoded
            )
        ):
            return url_for("dashboard")

        allowed = {
            "/dashboard",
            "/ganado",
            "/rancho",
            "/monitoreo",
            "/cuenta",
        }

        animal_page = re.fullmatch(
            r"/vaca/[A-Za-z0-9_-]+",
            parsed.path,
        )

        if parsed.path not in allowed and not animal_page:
            return url_for("dashboard")

        return parsed.path

    def consume_limit(
        scope,
        limit,
        seconds,
        identifier="",
    ):
        now = datetime.now(timezone.utc)
        bucket = int(now.timestamp()) // seconds

        raw_key = (
            f"{scope}:{request.remote_addr}:"
            f"{identifier}:{bucket}"
        )

        key = hashlib.sha256(
            raw_key.encode()
        ).hexdigest()

        update = {
            "$inc": {
                "total": 1,
            },
            "$setOnInsert": {
                "expires_at": now + timedelta(
                    seconds=seconds * 2
                ),
            },
        }

        try:
            row = database[
                "auth_intentos"
            ].find_one_and_update(
                {"_id": key},
                update,
                upsert=True,
                return_document=ReturnDocument.AFTER,
            )

        except DuplicateKeyError:
            row = database[
                "auth_intentos"
            ].find_one_and_update(
                {"_id": key},
                update,
                return_document=ReturnDocument.AFTER,
            )

        return row["total"] <= limit

    public = {
        "inicio",
        "static",
        "auth.login",
        "auth.register",
        "auth.demo",
        "auth.logout",
        "auth.workspace",
        "auth.health",
    }

    @app.before_request
    def select_workspace():
        g.owner_id = None
        g.is_demo = request.path.startswith("/demo/")
        g.auth_via_token = False

        if (
            request.endpoint is None
            or request.endpoint == "static"
        ):
            return None

        if request.endpoint not in public:
            authorization = request.headers.get(
                "Authorization",
                "",
            )

            if g.is_demo:
                if request.method not in {
                    "GET",
                    "HEAD",
                    "OPTIONS",
                }:
                    return jsonify(
                        error=(
                            "La demostración es de solo lectura. "
                            "Crea una cuenta para registrar tus datos."
                        )
                    ), 403

            elif authorization:
                if (
                    not request.path.startswith("/api/")
                    or not authorization.startswith("Bearer ")
                ):
                    return jsonify(
                        error="Credencial de API inválida."
                    ), 401

                token = authorization[7:]

                if not 32 <= len(token) <= 128:
                    return jsonify(
                        error="Credencial de API inválida."
                    ), 401

                token_hash = hashlib.sha256(
                    token.encode()
                ).hexdigest()

                row = database["usuarios"].find_one(
                    {"api_token_hash": token_hash}
                )

                if not row:
                    return jsonify(
                        error="Credencial de API inválida."
                    ), 401

                g.owner_id = str(row["_id"])
                g.is_demo = False
                g.auth_via_token = True

                read_only = request.method in {
                    "GET",
                    "HEAD",
                    "OPTIONS",
                }

                sending_measurement = (
                    request.endpoint == "registrar_medicion"
                    and request.method == "POST"
                )

                if not read_only and not sending_measurement:
                    return jsonify(
                        error=(
                            "Esta credencial solo permite consultar "
                            "datos y enviar mediciones."
                        )
                    ), 403

            elif current_user.is_authenticated:
                g.owner_id = current_user.id

            else:
                return unauthorized()

        if (
            request.method not in {
                "GET",
                "HEAD",
                "OPTIONS",
            }
            and not g.auth_via_token
        ):
            csrf.protect()

        if (
            is_api()
            and request.method in {
                "POST",
                "PATCH",
                "PUT",
            }
        ):
            payload = request.get_json(silent=True)

            if not isinstance(payload, dict):
                return jsonify(
                    error="Envía un objeto JSON válido."
                ), 400

            metadata = payload.get("metadata")

            supplied_owner = (
                "owner_id" in payload
                or (
                    isinstance(metadata, dict)
                    and "owner_id" in metadata
                )
            )

            if supplied_owner:
                return jsonify(
                    error=(
                        "El propietario de los datos "
                        "se asigna automáticamente."
                    )
                ), 400

        return None

    @app.context_processor
    def auth_context():
        is_demo = getattr(
            g,
            "is_demo",
            False,
        )

        def workspace_url(endpoint, **values):
            target = (
                "demo." + endpoint
                if is_demo
                else endpoint
            )

            return url_for(
                target,
                **values,
            )

        return {
            "is_demo": is_demo,
            "account_user": current_user,
            "workspace_url": workspace_url,
        }

    @app.after_request
    def response_headers(response):
        if request.endpoint != "static":
            response.headers["Cache-Control"] = "no-store"

        response.headers[
            "X-Content-Type-Options"
        ] = "nosniff"

        response.headers["X-Frame-Options"] = "DENY"

        response.headers[
            "Referrer-Policy"
        ] = "strict-origin-when-cross-origin"

        return response

    @app.errorhandler(CSRFError)
    def csrf_error(error):
        message = (
            "La sesión del formulario venció. "
            "Recarga la página y vuelve a intentarlo."
        )

        if is_api():
            return jsonify(error=message), 400

        return render_template(
            "auth/error.html",
            message=message,
        ), 400

    @app.errorhandler(PyMongoError)
    def database_error(error):
        app.logger.error(
            "Error de base de datos: %s",
            type(error).__name__,
        )

        if isinstance(error, DuplicateKeyError):
            message = "Ese registro ya existe en tu cuenta."
            status = 409

        else:
            message = (
                "No se pudo conectar con la base de datos. "
                "Intenta de nuevo en un momento."
            )
            status = 503

        if is_api():
            return jsonify(
                error=message
            ), status

        if "_login_user" not in g:
            g._login_user = AnonymousUserMixin()

        return render_template(
            "auth/error.html",
            message=message,
        ), status

    @app.errorhandler(HTTPException)
    def http_error(error):
        if is_api():
            return jsonify(
                error=error.description
            ), error.code

        return render_template(
            "auth/error.html",
            message=error.description,
        ), error.code

    @auth.route(
        "/registro",
        methods=["GET", "POST"],
    )
    def register():
        if current_user.is_authenticated:
            return redirect(
                url_for("auth.workspace")
            )

        error = None

        if request.method == "POST":
            ensure_indexes()

            nombre = request.form.get(
                "nombre",
                "",
            ).strip()

            email = request.form.get(
                "email",
                "",
            ).strip().casefold()

            password = request.form.get(
                "password",
                "",
            )

            if not consume_limit(
                "registro",
                5,
                3600,
            ):
                return render_template(
                    "auth/register.html",
                    error=(
                        "Has realizado varios intentos. "
                        "Intenta más tarde."
                    ),
                ), 429

            if not 2 <= len(nombre) <= 100:
                error = (
                    "Escribe tu nombre, "
                    "entre 2 y 100 caracteres."
                )

            elif (
                len(email) > 254
                or not re.fullmatch(
                    r"[^\s@]+@[^\s@]+\.[^\s@]+",
                    email,
                )
            ):
                error = (
                    "Escribe un correo electrónico válido."
                )

            elif not 10 <= len(password) <= 256:
                error = (
                    "La contraseña debe tener "
                    "entre 10 y 256 caracteres."
                )

            elif password != request.form.get(
                "confirm_password",
                "",
            ):
                error = "Las contraseñas no coinciden."

            else:
                user = {
                    "_id": uuid.uuid4().hex,
                    "nombre": nombre,
                    "email": email,
                    "password_hash": generate_password_hash(
                        password
                    ),
                    "created_at": datetime.now(
                        timezone.utc
                    ),
                }

                try:
                    database["usuarios"].insert_one(user)

                except DuplicateKeyError:
                    error = (
                        "Ese correo ya tiene una cuenta. "
                        "Puedes iniciar sesión."
                    )

                else:
                    session.clear()

                    login_user(
                        User(user),
                        fresh=True,
                    )

                    session.permanent = True

                    return redirect(
                        url_for("pagina_ganado")
                    )

        return render_template(
            "auth/register.html",
            error=error,
        ), (400 if error else 200)

    @auth.route(
        "/login",
        methods=["GET", "POST"],
    )
    def login():
        if current_user.is_authenticated:
            return redirect(
                url_for("auth.workspace")
            )

        error = None

        if request.method == "POST":
            ensure_indexes()

            email = request.form.get(
                "email",
                "",
            ).strip().casefold()[:254]

            password = request.form.get(
                "password",
                "",
            )

            blocked = (
                not consume_limit(
                    "login_ip",
                    30,
                    900,
                )
                or not consume_limit(
                    "login_cuenta",
                    8,
                    900,
                    email,
                )
            )

            if blocked:
                return render_template(
                    "auth/login.html",
                    error=(
                        "Demasiados intentos. Espera unos "
                        "minutos antes de volver a intentarlo."
                    ),
                ), 429

            user = database["usuarios"].find_one(
                {"email": email}
            )

            password_hash = (
                user["password_hash"]
                if user
                else dummy_hash
            )

            valid = (
                len(password) <= 256
                and check_password_hash(
                    password_hash,
                    password,
                )
            )

            if not user or not valid:
                error = (
                    "El correo o la contraseña "
                    "no son correctos."
                )

            else:
                next_url = safe_next(
                    request.form.get("next")
                )

                session.clear()

                login_user(
                    User(user),
                    fresh=True,
                )

                session.permanent = True

                return redirect(next_url)

        return render_template(
            "auth/login.html",
            error=error,
        ), (400 if error else 200)

    @auth.post("/logout")
    def logout():
        logout_user()
        session.clear()

        return redirect(
            url_for("inicio")
        )

    @auth.get("/demo")
    def demo():
        return redirect(
            url_for("demo.dashboard")
        )

    @auth.get("/mi-cuenta")
    @login_required
    def workspace():
        return redirect(
            url_for("dashboard")
        )

    @auth.route(
        "/cuenta",
        methods=["GET", "POST"],
    )
    @login_required
    def account():
        token = None

        if request.method == "POST":
            if not consume_limit(
                "token",
                10,
                3600,
                current_user.id,
            ):
                abort(
                    429,
                    description=(
                        "Has renovado varias veces "
                        "la credencial. Intenta más tarde."
                    ),
                )

            if request.form.get("action") == "revoke":
                database["usuarios"].update_one(
                    {"_id": current_user.id},
                    {
                        "$unset": {
                            "api_token_hash": "",
                            "api_token_created_at": "",
                        }
                    },
                )

                return redirect(
                    url_for(
                        "auth.account",
                        revoked="1",
                    )
                )

            token = secrets.token_urlsafe(32)

            token_hash = hashlib.sha256(
                token.encode()
            ).hexdigest()

            database["usuarios"].update_one(
                {"_id": current_user.id},
                {
                    "$set": {
                        "api_token_hash": token_hash,
                        "api_token_created_at": datetime.now(
                            timezone.utc
                        ),
                    }
                },
            )

        return render_template(
            "auth/account.html",
            token=token,
        )

    @auth.get("/healthz")
    def health():
        return jsonify(status="ok")

    app.register_blueprint(auth)