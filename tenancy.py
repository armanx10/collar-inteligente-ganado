"""Acceso a los registros de la cuenta activa."""

from copy import deepcopy

from flask import abort, g, has_request_context


COLLECTIONS = {
    "vacas",
    "collares",
    "mediciones",
    "pesajes",
    "alertas",
    "ranchos",
}


class TenantCollection:
    def __init__(self, collection, name):
        self._collection = collection

        self._owner_field = (
            "metadata.owner_id"
            if name == "mediciones"
            else "owner_id"
        )

    def _scope(self, query=None):
        if not has_request_context():
                raise RuntimeError("El acceso a datos requiere una cuenta activa.")

        if getattr(g, "is_demo", False):
            owner = {self._owner_field: {"$exists": False}}
            if self._collection.name != "ranchos":
                campo_id = (
                    "metadata.vaca_id"
                    if self._collection.name == "mediciones"
                    else "vaca_id"
                )
                owner[campo_id] = {
                    "$nin": ["02259012", "12345678", "32145389", "0208345"]
                }
        elif getattr(g, "owner_id", None):
            owner = {self._owner_field: g.owner_id}
        else:
            abort(401)

            return {"$and": [owner, deepcopy(query or {})]}

    def _require_write(self):
        if (
            getattr(g, "is_demo", False)
            or not getattr(g, "owner_id", None)
        ):
            abort(
                403,
                description=(
                    "La demostración es de solo lectura."
                )
            )

    def find(self, query=None, *args, **kwargs):
        return self._collection.find(
            self._scope(query),
            *args,
            **kwargs
        )

    def find_one(self, query=None, *args, **kwargs):
        return self._collection.find_one(
            self._scope(query),
            *args,
            **kwargs
        )

    def insert_one(self, document, *args, **kwargs):
        self._require_write()

        document = deepcopy(document)

        if self._owner_field == "metadata.owner_id":
            metadata = document.setdefault(
                "metadata",
                {}
            )

            if not isinstance(metadata, dict):
                abort(
                    400,
                    description="Metadata debe ser un objeto."
                )

            metadata["owner_id"] = g.owner_id
            document.pop("owner_id", None)

        else:
            document["owner_id"] = g.owner_id

        return self._collection.insert_one(
            document,
            *args,
            **kwargs
        )

    def update_one(
        self,
        query,
        update,
        *args,
        **kwargs
    ):
        self._require_write()

        if kwargs.get("upsert"):
            raise ValueError(
                "Las actualizaciones no permiten upsert."
            )

        if (
            not isinstance(update, dict)
            or any(
                not key.startswith("$")
                for key in update
            )
        ):
            raise ValueError(
                "Solo se permiten actualizaciones por campos."
            )

        for operation, fields in update.items():
            if not isinstance(fields, dict):
                raise ValueError(
                    "Actualización inválida."
                )

            for field, value in fields.items():
                cambia_propietario = (
                    field == self._owner_field
                    or self._owner_field.startswith(field + ".")
                    or field.startswith(self._owner_field + ".")
                )

                if cambia_propietario:
                    raise ValueError(
                        "No se puede cambiar el propietario."
                    )

                if operation == "$rename":
                    cambia_destino = (
                        value == self._owner_field
                        or self._owner_field.startswith(value + ".")
                        or value.startswith(self._owner_field + ".")
                    )

                    if cambia_destino:
                        raise ValueError(
                            "No se puede cambiar el propietario."
                        )

        return self._collection.update_one(
            self._scope(query),
            update,
            *args,
            **kwargs
        )

    def delete_one(self, query, *args, **kwargs):
        self._require_write()

        return self._collection.delete_one(
            self._scope(query),
            *args,
            **kwargs
        )


class TenantDatabase:
    def __init__(self, database):
        self._database = database

    def __getitem__(self, name):
        if name not in COLLECTIONS:
            raise ValueError(
                "Colección no disponible en este espacio."
            )

        return TenantCollection(
            self._database[name],
            name
        )