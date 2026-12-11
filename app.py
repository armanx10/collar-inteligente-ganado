"""Plataforma de monitoreo con datos separados por cuenta."""

from datetime import datetime, timezone
import math
import os
import re
import uuid

from bson import ObjectId
from flask import (
    Flask,
    abort,
    jsonify,
    render_template,
    request,
)
from pymongo.errors import PyMongoError

from auth import init_auth
from database import db as raw_db
from tenancy import TenantDatabase


app = Flask(__name__)

init_auth(app, raw_db)

db = TenantDatabase(raw_db)


def convertir_datetime_a_string(value):
    if isinstance(value, datetime):
        fecha = (
            value
            if value.tzinfo
            else value.replace(tzinfo=timezone.utc)
        )
        return fecha.isoformat()

    if isinstance(value, ObjectId):
        return str(value)

    if isinstance(value, dict):
        return {
            key: convertir_datetime_a_string(item)
            for key, item in value.items()
            if key != "owner_id"
        }

    if isinstance(value, list):
        return [
            convertir_datetime_a_string(item)
            for item in value
        ]

    return value


def respuesta(value, status=200):
    return jsonify(
        convertir_datetime_a_string(value)
    ), status


def obtener_vaca_de_cuenta(vaca_id):
    vaca = db["vacas"].find_one(
        {"vaca_id": vaca_id},
        {"_id": 0},
    )

    if not vaca:
        abort(
            404,
            description=(
                "Vaca no encontrada en este espacio de trabajo."
            ),
        )

    return vaca


def texto(
    datos,
    campo,
    maximo=100,
    predeterminado="",
):
    value = datos.get(campo, predeterminado)

    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value.strip()) > maximo
    ):
        abort(
            400,
            description=(
                f"El campo {campo} debe tener "
                f"entre 1 y {maximo} caracteres."
            ),
        )

    return value.strip()


def identificador(datos, campo):
    value = texto(datos, campo, 64)

    if not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        abort(
            400,
            description=(
                f"El campo {campo} solo admite letras, "
                "números, guiones y guiones bajos."
            ),
        )

    return value


def numero_finito(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def verificar_perimetro_medicion(
    vaca_id,
    collar_id,
    ubicacion,
    timestamp,
):
    if not ubicacion:
        return None

    longitud, latitud = ubicacion["coordinates"]

    rancho = db["ranchos"].find_one(
        {"estado": "activo"},
        sort=[("fecha_creacion", -1)],
    )

    if not rancho:
        return None

    contiene = db["ranchos"].find_one(
        {
            "_id": rancho["_id"],
            "ubicacion": {
                "$geoIntersects": {
                    "$geometry": ubicacion,
                }
            },
        }
    ) is not None

    perimetro = {
        "dentro": contiene,
        "rancho_id": rancho.get("rancho_id"),
        "rancho_nombre": rancho.get("nombre"),
        "latitud": latitud,
        "longitud": longitud,
    }

    db["vacas"].update_one(
        {"vaca_id": vaca_id},
        {
            "$set": {
                "ubicacion_actual": ubicacion,
                "dentro_perimetro": contiene,
                "ultima_actualizacion_ubicacion": timestamp,
            }
        },
    )

    alerta_existente = db["alertas"].find_one(
        {
            "vaca_id": vaca_id,
            "collar_id": collar_id,
            "tipo": "fuera_perimetro",
            "atendida": False,
        }
    )

    if not contiene and not alerta_existente:
        db["alertas"].insert_one(
            {
                "vaca_id": vaca_id,
                "collar_id": collar_id,
                "timestamp": timestamp,
                "tipo": "fuera_perimetro",
                "ubicacion": ubicacion,
                "rancho_id": rancho.get("rancho_id"),
                "valor": {
                    "latitud": latitud,
                    "longitud": longitud,
                },
                "descripcion": (
                    f"La vaca {vaca_id} salió del perímetro "
                    f"del rancho {rancho.get('nombre', 'sin nombre')}"
                ),
                "atendida": False,
            }
        )

    return perimetro


@app.get("/")
def inicio():
    return render_template("index.html")


@app.get("/dashboard")
def dashboard():
    return render_template("dashboard.html")


@app.get("/vaca/<vaca_id>")
def detalle_vaca(vaca_id):
    obtener_vaca_de_cuenta(vaca_id)

    return render_template(
        "vaca.html",
        vaca_id=vaca_id,
    )


@app.get("/rancho")
def pagina_rancho():
    return render_template("rancho.html")


@app.get("/monitoreo")
def monitoreo():
    return render_template("monitoreo.html")


@app.get("/ganado")
def pagina_ganado():
    return render_template("ganado.html")


@app.route(
    "/api/vacas",
    methods=["GET", "POST"],
)
def obtener_vacas():
    if request.method == "GET":
        vacas = list(
            db["vacas"].find(
                {},
                {"_id": 0},
            )
        )

        return respuesta(vacas)

    datos = request.get_json()

    vaca_id = identificador(datos, "vaca_id")
    collar_id = identificador(datos, "collar_id")

    nombre = texto(datos, "nombre")
    raza = texto(datos, "raza")
    sexo = texto(datos, "sexo").upper()

    estado = texto(
        datos,
        "estado",
        predeterminado="activa",
    ).lower()

    if (
        sexo not in {"MACHO", "HEMBRA"}
        or estado not in {"activa", "inactiva"}
    ):
        abort(
            400,
            description="Selecciona un sexo y un estado válidos.",
        )

    if db["vacas"].find_one({"vaca_id": vaca_id}):
        abort(
            409,
            description=(
                f"Ya existe una vaca con el ID "
                f"{vaca_id} en tu cuenta."
            ),
        )

    if db["collares"].find_one({"collar_id": collar_id}):
        abort(
            409,
            description=(
                f"El collar {collar_id} "
                "ya está registrado en tu cuenta."
            ),
        )

    edad = datos.get("edad")
    peso = datos.get("peso")

    try:
        if edad not in (None, ""):
            if (
                isinstance(edad, bool)
                or float(edad) != int(edad)
                or not 0 <= int(edad) <= 30
            ):
                raise ValueError

            edad = int(edad)

        else:
            edad = None

        if peso not in (None, ""):
            if (
                isinstance(peso, bool)
                or not math.isfinite(float(peso))
                or float(peso) <= 0
            ):
                raise ValueError

            peso = float(peso)

        else:
            peso = None

    except (ValueError, TypeError, OverflowError):
        abort(
            400,
            description=(
                "La edad debe ser un entero de 0 a 30; "
                "el peso debe ser un número mayor que cero."
            ),
        )

    vaca = {
        "vaca_id": vaca_id,
        "nombre": nombre,
        "raza": raza,
        "edad": edad,
        "peso": peso,
        "sexo": sexo,
        "collar_id": collar_id,
        "estado": estado,
    }

    collar = {
        "collar_id": collar_id,
        "vaca_id": vaca_id,
        "modelo": "ESP32",
        "estado": (
            "activo"
            if estado == "activa"
            else "inactivo"
        ),
        "fecha_instalacion": datetime.now(timezone.utc),
    }

    resultado_collar = db["collares"].insert_one(collar)

    try:
        resultado_vaca = db["vacas"].insert_one(vaca)

    except PyMongoError:
        db["collares"].delete_one(
            {"_id": resultado_collar.inserted_id}
        )
        raise

    vaca["_id"] = resultado_vaca.inserted_id
    collar["_id"] = resultado_collar.inserted_id

    return respuesta(
        {
            "mensaje": "Vaca registrada correctamente.",
            "vaca": vaca,
            "collar": collar,
        },
        201,
    )


@app.get("/api/vacas/<vaca_id>")
def obtener_vaca(vaca_id):
    return respuesta(
        obtener_vaca_de_cuenta(vaca_id)
    )


@app.patch("/api/vacas/<vaca_id>/estado")
def cambiar_estado_vaca(vaca_id):
    estado = texto(
        request.get_json(),
        "estado",
    ).lower()

    if estado not in {"activa", "inactiva"}:
        abort(
            400,
            description="El estado debe ser activa o inactiva.",
        )

    vaca = obtener_vaca_de_cuenta(vaca_id)

    db["vacas"].update_one(
        {"vaca_id": vaca_id},
        {"$set": {"estado": estado}},
    )

    db["collares"].update_one(
        {
            "collar_id": vaca.get("collar_id"),
            "vaca_id": vaca_id,
        },
        {
            "$set": {
                "estado": (
                    "activo"
                    if estado == "activa"
                    else "inactivo"
                )
            }
        },
    )

    return respuesta(
        {
            "mensaje": "Estado actualizado correctamente.",
            "vaca_id": vaca_id,
            "estado": estado,
        }
    )


@app.get("/api/vacas/<vaca_id>/mediciones")
def obtener_mediciones(vaca_id):
    obtener_vaca_de_cuenta(vaca_id)

    mediciones = list(
        db["mediciones"].find(
            {"metadata.vaca_id": vaca_id},
            {"_id": 0},
        ).sort("timestamp", -1)
    )

    return respuesta(mediciones)


@app.get("/api/vacas/<vaca_id>/ultima-medicion")
def obtener_ultima_medicion(vaca_id):
    obtener_vaca_de_cuenta(vaca_id)

    medicion = db["mediciones"].find_one(
        {"metadata.vaca_id": vaca_id},
        {"_id": 0},
        sort=[("timestamp", -1)],
    )

    if not medicion:
        abort(
            404,
            description="No existen mediciones para esta vaca.",
        )

    return respuesta(medicion)


@app.get("/api/vacas/<vaca_id>/pesajes")
def obtener_pesajes(vaca_id):
    obtener_vaca_de_cuenta(vaca_id)

    pesajes = list(
        db["pesajes"].find(
            {"vaca_id": vaca_id},
            {"_id": 0},
        ).sort("fecha", 1)
    )

    return respuesta(pesajes)


@app.get("/api/alertas")
def obtener_alertas():
    alertas = list(
        db["alertas"].find(
            {},
            {"_id": 0},
        ).sort("timestamp", -1)
    )

    return respuesta(alertas)


@app.get("/api/vacas/<vaca_id>/resumen")
def obtener_resumen_vaca(vaca_id):
    vaca = obtener_vaca_de_cuenta(vaca_id)

    ultima_medicion = db["mediciones"].find_one(
        {"metadata.vaca_id": vaca_id},
        {"_id": 0},
        sort=[("timestamp", -1)],
    )

    ultimo_peso = db["pesajes"].find_one(
        {"vaca_id": vaca_id},
        {"_id": 0},
        sort=[("fecha", -1)],
    )

    alertas = list(
        db["alertas"].find(
            {
                "vaca_id": vaca_id,
                "atendida": False,
            },
            {"_id": 0},
        ).sort("timestamp", -1)
    )

    return respuesta(
        {
            "vaca": vaca,
            "ultima_medicion": ultima_medicion,
            "ultimo_peso": ultimo_peso,
            "alertas": alertas,
        }
    )


@app.post("/api/mediciones")
def registrar_medicion():
    datos = request.get_json()
    metadata = datos.get("metadata")

    if not isinstance(metadata, dict):
        abort(
            400,
            description="Metadata debe incluir vaca_id y collar_id.",
        )

    vaca_id = identificador(metadata, "vaca_id")
    collar_id = identificador(metadata, "collar_id")

    vaca = obtener_vaca_de_cuenta(vaca_id)

    collar = db["collares"].find_one(
        {"collar_id": collar_id}
    )

    if not collar:
        abort(
            404,
            description="El collar no existe en tu cuenta.",
        )

    if (
        vaca.get("collar_id") != collar_id
        or collar.get("vaca_id") != vaca_id
    ):
        abort(
            400,
            description="El collar no está asignado a esta vaca.",
        )

    if (
        vaca.get("estado", "activa") != "activa"
        or collar.get("estado", "activo") != "activo"
    ):
        abort(
            409,
            description=(
                "La vaca y su collar deben estar activos "
                "para recibir mediciones."
            ),
        )

    try:
        if "timestamp" in datos:
            timestamp = datetime.fromisoformat(
                datos["timestamp"].replace("Z", "+00:00")
            )
        else:
            timestamp = datetime.now(timezone.utc)

        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(
                tzinfo=timezone.utc
            )

        timestamp = timestamp.astimezone(timezone.utc)

    except (ValueError, TypeError, AttributeError, OverflowError):
        abort(
            400,
            description="Formato de timestamp inválido.",
        )

    medicion = {
        "metadata": {
            "vaca_id": vaca_id,
            "collar_id": collar_id,
        },
        "timestamp": timestamp,
    }

    campos_numericos = (
        "temperatura",
        "frecuencia_cardiaca",
        "frecuencia_respiratoria",
        "voltaje_bateria",
        "movimientos_ruminales",
        "ganancia_diaria_peso_estimada",
        "indice_riesgo_parasitario",
    )

    for campo in campos_numericos:
        if campo in datos:
            if not numero_finito(datos[campo]):
                abort(
                    400,
                    description=(
                        f"El campo {campo} debe ser un número finito."
                    ),
                )

            medicion[campo] = datos[campo]

    if "movimiento" in datos:
        movimiento = datos["movimiento"]

        if not isinstance(movimiento, dict):
            abort(
                400,
                description="Movimiento debe ser un objeto.",
            )

        medicion["movimiento"] = {}

        for sensor in ("acelerometro", "giroscopio"):
            if sensor in movimiento:
                ejes = movimiento[sensor]

                if (
                    not isinstance(ejes, dict)
                    or not all(
                        numero_finito(ejes.get(eje))
                        for eje in ("x", "y", "z")
                    )
                ):
                    abort(
                        400,
                        description=(
                            f"El sensor {sensor} debe incluir "
                            "los ejes x, y, z numéricos."
                        ),
                    )

                medicion["movimiento"][sensor] = {
                    eje: ejes[eje]
                    for eje in ("x", "y", "z")
                }

    if "origen" in datos:
        if datos["origen"] not in (
            "simulador",
            "hardware",
        ):
            abort(
                400,
                description="Origen de medición inválido.",
            )

        medicion["origen"] = datos["origen"]

    if "ubicacion" in datos:
        ubicacion = datos["ubicacion"]

        coords = (
            ubicacion.get("coordinates")
            if isinstance(ubicacion, dict)
            else None
        )

        ubicacion_valida = (
            isinstance(ubicacion, dict)
            and ubicacion.get("type") == "Point"
            and isinstance(coords, list)
            and len(coords) == 2
            and all(numero_finito(n) for n in coords)
            and -180 <= coords[0] <= 180
            and -90 <= coords[1] <= 90
        )

        if not ubicacion_valida:
            abort(
                400,
                description=(
                    "La ubicación debe ser un punto con "
                    "[longitud, latitud] válidas."
                ),
            )

        medicion["ubicacion"] = {
            "type": "Point",
            "coordinates": coords,
        }

    lecturas_principales = (
        "temperatura",
        "frecuencia_cardiaca",
        "ubicacion",
        "voltaje_bateria",
        "frecuencia_respiratoria",
    )

    if not any(
        campo in medicion
        for campo in lecturas_principales
    ):
        abort(
            400,
            description="Incluye al menos una lectura del collar.",
        )

    perimetro = verificar_perimetro_medicion(
        vaca_id,
        collar_id,
        medicion.get("ubicacion"),
        timestamp,
    )

    if perimetro is not None:
        medicion["perimetro"] = perimetro

    resultado = db["mediciones"].insert_one(medicion)

    return respuesta(
        {
            "mensaje": "Medición registrada correctamente.",
            "id": resultado.inserted_id,
            "perimetro": perimetro,
        },
        201,
    )


@app.get("/api/vacas/ubicaciones")
def obtener_ubicaciones_vacas():
    registros = []

    for vaca in db["vacas"].find({}, {"_id": 0}):
        medicion = db["mediciones"].find_one(
            {
                "metadata.vaca_id": vaca["vaca_id"],
                "ubicacion.type": "Point",
            },
            {"_id": 0},
            sort=[("timestamp", -1)],
        )

        registro = {
            key: vaca.get(key)
            for key in (
                "vaca_id",
                "nombre",
                "collar_id",
                "estado",
            )
        }

        registro.update(
            ubicacion=vaca.get("ubicacion_actual"),
            dentro_perimetro=vaca.get("dentro_perimetro"),
            timestamp=vaca.get(
                "ultima_actualizacion_ubicacion"
            ),
        )

        if medicion:
            registro.update(
                ubicacion=medicion.get("ubicacion"),
                timestamp=medicion.get("timestamp"),
                dentro_perimetro=medicion.get(
                    "perimetro",
                    {},
                ).get(
                    "dentro",
                    registro["dentro_perimetro"],
                ),
            )

        registros.append(registro)

    return respuesta(registros)


@app.post("/api/ranchos")
def guardar_rancho():
    datos = request.get_json()

    nombre = texto(
        datos,
        "nombre",
        predeterminado="Rancho principal",
    )

    puntos = datos.get("puntos")

    if (
        not isinstance(puntos, list)
        or not 3 <= len(puntos) <= 500
    ):
        abort(
            400,
            description=(
                "El perímetro debe tener entre 3 y 500 puntos."
            ),
        )

    puntos_validos = all(
        isinstance(punto, list)
        and len(punto) == 2
        and all(numero_finito(n) for n in punto)
        and -180 <= punto[0] <= 180
        and -90 <= punto[1] <= 90
        for punto in puntos
    )

    if not puntos_validos:
        abort(
            400,
            description=(
                "Cada punto debe tener "
                "[longitud, latitud] válidas."
            ),
        )

    if len({tuple(punto) for punto in puntos}) < 3:
        abort(
            400,
            description="Marca al menos tres puntos diferentes.",
        )

    coordenadas = list(puntos)

    if coordenadas[0] != coordenadas[-1]:
        coordenadas.append(coordenadas[0])

    rancho_id = (
        "RANCHO-" + uuid.uuid4().hex[:8].upper()
    )

    documento = {
        "rancho_id": rancho_id,
        "nombre": nombre,
        "fecha_creacion": datetime.now(timezone.utc),
        "ubicacion": {
            "type": "Polygon",
            "coordinates": [coordenadas],
        },
        "puntos": len(coordenadas) - 1,
        "estado": "activo",
    }

    resultado = db["ranchos"].insert_one(documento)

    return respuesta(
        {
            "mensaje": "Rancho guardado correctamente.",
            "rancho_id": rancho_id,
            "id": resultado.inserted_id,
        },
        201,
    )


@app.get("/api/ranchos")
def obtener_ranchos():
    ranchos = list(
        db["ranchos"].find().sort(
            "fecha_creacion",
            -1,
        )
    )

    return respuesta(ranchos)


# Reutilizar las páginas y consultas en la demo de solo lectura.
for regla in list(app.url_map.iter_rules()):
    if (
        regla.endpoint not in {"inicio", "static"}
        and not regla.endpoint.startswith("auth.")
    ):
        app.add_url_rule(
            "/demo" + regla.rule,
            endpoint="demo." + regla.endpoint,
            view_func=app.view_functions[regla.endpoint],
            methods=sorted(regla.methods),
        )


if __name__ == "__main__":
    app.run(
        host="127.0.0.1",
        port=5000,
        debug=os.environ.get("FLASK_DEBUG") == "1",
    )