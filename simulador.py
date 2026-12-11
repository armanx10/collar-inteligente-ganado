import argparse
import random
import time
from datetime import datetime, timezone

import requests

from cliente_api import ClienteGanado


ubicaciones = {}
baterias = {}
centro = [-103.7245, 19.2431]


def obtener_ubicacion(vaca_id):
    if vaca_id not in ubicaciones:
        ubicaciones[vaca_id] = [
            centro[0] + random.uniform(-0.0003, 0.0003),
            centro[1] + random.uniform(-0.0003, 0.0003),
        ]
    else:
        ubicaciones[vaca_id][0] += random.uniform(-0.0001, 0.0001)
        ubicaciones[vaca_id][1] += random.uniform(-0.0001, 0.0001)

    ubicaciones[vaca_id][0] = max(-180, min(180, ubicaciones[vaca_id][0]))
    ubicaciones[vaca_id][1] = max(-90, min(90, ubicaciones[vaca_id][1]))
    return {"type": "Point", "coordinates": list(ubicaciones[vaca_id])}


def obtener_bateria(vaca_id):
    if vaca_id not in baterias:
        baterias[vaca_id] = random.uniform(3.80, 4.15)
    else:
        baterias[vaca_id] = max(3.20, baterias[vaca_id] - random.uniform(0.005, 0.02))
    return round(baterias[vaca_id], 2)


def generar_medicion(vaca):
    vaca_id = vaca["vaca_id"]

    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "origen": "simulador",
        "metadata": {"vaca_id": vaca_id, "collar_id": vaca["collar_id"]},
        "temperatura": round(random.uniform(38.0, 39.5), 2),
        "frecuencia_cardiaca": random.randint(65, 85),
        "frecuencia_respiratoria": random.randint(20, 30),
        "movimiento": {
            "acelerometro": {
                "x": round(random.uniform(-1.0, 1.0), 3),
                "y": round(random.uniform(-1.0, 1.0), 3),
                "z": round(random.uniform(0.5, 1.2), 3),
            },
            "giroscopio": {
                eje: round(random.uniform(-0.2, 0.2), 3)
                for eje in ("x", "y", "z")
            },
        },
        "movimientos_ruminales": random.randint(10, 25),
        "ganancia_diaria_peso_estimada": round(random.uniform(0.30, 0.75), 2),
        "indice_riesgo_parasitario": round(random.uniform(0.05, 0.80), 2),
        "ubicacion": obtener_ubicacion(vaca_id),
        "voltaje_bateria": obtener_bateria(vaca_id),
    }


def ejecutar_simulador(una_vez=False, intervalo=30):
    cliente = ClienteGanado()

    ranchos = cliente.ranchos()
    if ranchos:
        vertices = ranchos[0]["ubicacion"]["coordinates"][0][:-1]
        if vertices:
            centro[:] = [
                sum(p[0] for p in vertices) / len(vertices),
                sum(p[1] for p in vertices) / len(vertices),
            ]

    print("Simulador de collar inteligente | Datos de prueba")
    while True:
        vacas = cliente.vacas_activas()
        if not vacas:
            print("Registra un animal activo con un collar en la sección Ganado.")

        for vaca in vacas:
            medicion = generar_medicion(vaca)
            cliente.enviar_medicion(medicion)
            print(f"{vaca['nombre']} | {medicion['temperatura']} °C | Medición guardada")

        if una_vez:
            return
        time.sleep(intervalo)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--una-vez", action="store_true")
    parser.add_argument("--intervalo", type=int, default=30)
    args = parser.parse_args()

    if args.intervalo < 5:
        parser.error("El intervalo mínimo es de 5 segundos.")

    try:
        ejecutar_simulador(args.una_vez, args.intervalo)
    except KeyboardInterrupt:
        print("Simulador detenido.")
    except (ValueError, RuntimeError, requests.RequestException) as error:
        print(f"No se pudo continuar: {error}")
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()