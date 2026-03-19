import io
import json
from typing import Any, Dict, Tuple

import oci
from fdk import response


class PayloadError(Exception):
    pass


def _parse_json_payload(data: io.BytesIO) -> Dict[str, Any]:
    try:
        raw = data.getvalue().decode("utf-8") if data else "{}"
        payload = json.loads(raw)
    except Exception as exc:
        raise PayloadError(f"Invalid JSON payload: {exc}") from exc

    db_system_ocid = payload.get("db_system_ocid")
    target_units = payload.get("target_compute_units")

    if not db_system_ocid or not isinstance(db_system_ocid, str):
        raise PayloadError("'db_system_ocid' is required and must be a string")

    if target_units is None:
        raise PayloadError("'target_compute_units' is required")

    try:
        target_units = float(target_units)
    except Exception as exc:
        raise PayloadError("'target_compute_units' must be a number") from exc

    if target_units <= 0:
        raise PayloadError("'target_compute_units' must be greater than zero")

    return {
        "db_system_ocid": db_system_ocid,
        "target_compute_units": target_units,
        "payload": payload,
    }


def _parse_ocid(ocid: str) -> Tuple[str, str]:
    # Typical format: ocid1.<resourceType>.<realm>.<regionKey>....
    parts = ocid.split(".")
    if len(parts) < 5 or parts[0] != "ocid1":
        raise PayloadError("Invalid OCID format")

    resource_type = parts[1].lower()
    region_token = parts[3].lower()
    if not region_token:
        raise PayloadError(
            "Could not determine region from OCID (resource may be global or malformed)"
        )

    return resource_type, region_token


def _resolve_region_identifier(region_token: str) -> str:
    if "-" in region_token:
        return region_token

    # Try SDK region mappings if available.
    for mapping_name in ["REGIONS_SHORT_NAMES", "REGION_KEY_NAME_MAPPING"]:
        mapping = getattr(oci.regions, mapping_name, None)
        if isinstance(mapping, dict):
            lowered = {str(k).lower(): str(v).lower() for k, v in mapping.items()}

            if region_token in lowered:
                candidate = lowered[region_token]
                if "-" in candidate:
                    return candidate

            # Some mappings are reversed in different SDK versions.
            for key, value in lowered.items():
                if region_token == value and "-" in key:
                    return key

    # Conservative fallback map for common region keys.
    fallback = {
        "iad": "us-ashburn-1",
        "phx": "us-phoenix-1",
        "sjc": "us-sanjose-1",
        "chi": "us-chicago-1",
        "lhr": "uk-london-1",
        "fra": "eu-frankfurt-1",
        "ams": "eu-amsterdam-1",
        "mad": "eu-madrid-1",
        "lin": "eu-milan-1",
        "zrh": "eu-zurich-1",
        "hyd": "ap-hyderabad-1",
        "bom": "ap-mumbai-1",
        "nrt": "ap-tokyo-1",
        "kix": "ap-osaka-1",
        "icn": "ap-seoul-1",
        "syd": "ap-sydney-1",
        "yul": "ca-montreal-1",
        "yyz": "ca-toronto-1",
        "scl": "sa-santiago-1",
        "gru": "sa-saopaulo-1",
        "jnb": "af-johannesburg-1",
        "dxb": "me-dubai-1",
    }
    return fallback.get(region_token, region_token)


def _resource_principal_signer():
    return oci.auth.signers.get_resource_principals_signer()


def _client_config(region: str) -> Dict[str, str]:
    return {"region": region}


def _work_request_id(response_obj: Any) -> str:
    headers = getattr(response_obj, "headers", {}) or {}
    return (
        headers.get("opc-work-request-id")
        or headers.get("opc-request-id")
        or ""
    )


def _as_int_compute_units(target_units: float, resource_type: str) -> int:
    if not float(target_units).is_integer():
        raise PayloadError(
            f"'{resource_type}' requires an integer compute value, got {target_units}"
        )
    return int(target_units)


def _first_non_empty_attr(obj: Any, *names: str) -> Any:
    for name in names:
        value = getattr(obj, name, None)
        if value not in (None, "", []):
            return value
    return None


def _mysql_db_system_client(region: str, signer: Any):
    client_cls = getattr(oci.mysql, "DbSystemClient", None)
    if client_cls is None:
        raise PayloadError("Installed OCI SDK does not expose oci.mysql.DbSystemClient")
    return client_cls(_client_config(region), signer=signer)


def _mysql_mysqlaas_client(region: str, signer: Any):
    client_cls = getattr(oci.mysql, "MysqlaasClient", None)
    if client_cls is None:
        raise PayloadError("Installed OCI SDK does not expose oci.mysql.MysqlaasClient")
    return client_cls(_client_config(region), signer=signer)


def _mysql_shape_family(shape_name: str) -> str:
    if not shape_name:
        return ""
    parts = shape_name.split(".")
    return ".".join(parts[:-1]) if len(parts) > 1 else shape_name


def _configuration_shape_name(configuration: Any) -> Any:
    return _first_non_empty_attr(configuration, "shape_name")


def _configuration_type(configuration: Any) -> str:
    value = _first_non_empty_attr(configuration, "type", "configuration_type")
    return str(value).upper() if value is not None else ""


def _configuration_display_name(configuration: Any) -> str:
    value = _first_non_empty_attr(configuration, "display_name")
    return str(value) if value is not None else ""


def _is_mysql_db_system_ha(db_system: Any) -> bool:
    value = _first_non_empty_attr(db_system, "is_highly_available")
    return bool(value)


def _is_ha_configuration(configuration: Any) -> bool:
    return _configuration_display_name(configuration).upper().endswith("HA")


def _resolve_mysql_shape_name(mysql_shape_client: Any, db_system: Any, target_units: int):
    compartment_id = _first_non_empty_attr(db_system, "compartment_id")
    availability_domain = _first_non_empty_attr(db_system, "availability_domain")
    current_shape_name = _first_non_empty_attr(db_system, "shape_name")

    if not compartment_id:
        raise PayloadError("Could not determine MySQL DB System compartment for shape lookup")

    list_shapes = getattr(mysql_shape_client, "list_shapes", None)
    if list_shapes is None:
        raise PayloadError("Installed OCI SDK does not expose mysql.list_shapes()")

    kwargs = {
        "compartment_id": compartment_id,
        "is_supported_for": ["DBSYSTEM"],
    }
    if availability_domain:
        kwargs["availability_domain"] = availability_domain

    shapes = list_shapes(**kwargs).data
    matching_shapes = [
        shape for shape in shapes
        if getattr(shape, "cpu_core_count", None) == target_units
    ]

    if not matching_shapes:
        available_units = sorted(
            {
                int(shape.cpu_core_count)
                for shape in shapes
                if getattr(shape, "cpu_core_count", None) is not None
            }
        )
        raise PayloadError(
            "No MySQL DB System shape matches the requested compute value "
            f"{target_units}. Available OCPU values in this AD: {available_units}"
        )

    current_shape_cpu_count = None
    if current_shape_name:
        for shape in shapes:
            if getattr(shape, "name", None) == current_shape_name:
                current_shape_cpu_count = getattr(shape, "cpu_core_count", None)
                break

    if current_shape_name:
        for shape in matching_shapes:
            if getattr(shape, "name", None) == current_shape_name:
                return shape.name, current_shape_name, current_shape_cpu_count

        current_family = _mysql_shape_family(current_shape_name)
        for shape in matching_shapes:
            candidate_name = getattr(shape, "name", "")
            if _mysql_shape_family(candidate_name) == current_family:
                return candidate_name, current_shape_name, current_shape_cpu_count

    return getattr(matching_shapes[0], "name", ""), current_shape_name, current_shape_cpu_count


def _resolve_mysql_configuration_id(
    mysql_shape_client: Any, db_system: Any, target_shape_name: str
) -> str:
    compartment_id = _first_non_empty_attr(db_system, "compartment_id")
    current_configuration_id = _first_non_empty_attr(db_system, "configuration_id")
    requires_ha_configuration = _is_mysql_db_system_ha(db_system)
    list_configurations = getattr(mysql_shape_client, "list_configurations", None)

    if not compartment_id:
        raise PayloadError("Could not determine MySQL DB System compartment for configuration lookup")
    if list_configurations is None:
        raise PayloadError("Installed OCI SDK does not expose mysql.list_configurations()")

    get_configuration = getattr(mysql_shape_client, "get_configuration", None)
    if current_configuration_id and get_configuration is not None:
        try:
            current_configuration = get_configuration(current_configuration_id).data
            if (
                _configuration_shape_name(current_configuration) == target_shape_name
                and _is_ha_configuration(current_configuration) == requires_ha_configuration
            ):
                return current_configuration_id
        except oci.exceptions.ServiceError:
            pass

    configurations = list_configurations(
        compartment_id=compartment_id,
        shape_name=target_shape_name,
        type=["DEFAULT", "CUSTOM"],
        lifecycle_state="ACTIVE",
    ).data

    default_matching_configurations = [
        configuration
        for configuration in configurations
        if _configuration_type(configuration) == "DEFAULT"
        and _is_ha_configuration(configuration) == requires_ha_configuration
    ]

    if default_matching_configurations:
        configuration_id = _first_non_empty_attr(
            default_matching_configurations[0], "id", "configuration_id"
        )
        if configuration_id:
            return configuration_id

    for configuration in configurations:
        if (
            _configuration_shape_name(configuration) == target_shape_name
            and _is_ha_configuration(configuration) == requires_ha_configuration
        ):
            configuration_id = _first_non_empty_attr(configuration, "id", "configuration_id")
            if configuration_id:
                return configuration_id

    available_names = sorted(
        {
            _configuration_display_name(configuration)
            for configuration in configurations
            if _configuration_display_name(configuration)
        }
    )
    raise PayloadError(
        "Could not resolve a compatible MySQL configuration for target shape "
        f"'{target_shape_name}' with HA={requires_ha_configuration}. "
        f"Available configurations: {available_names}"
    )


def _build_mysql_update_details(model: Any, shape_name: str, configuration_id: str) -> Any:
    errors = []

    try:
        details = model(shape_name=shape_name, configuration_id=configuration_id)
        if (
            getattr(details, "shape_name", None) == shape_name
            and getattr(details, "configuration_id", None) == configuration_id
        ):
            return details
        errors.append("constructor did not persist shape_name/configuration_id")
    except (AttributeError, TypeError, ValueError) as exc:
        errors.append(f"constructor: {exc}")

    try:
        details = model()
        setattr(details, "shape_name", shape_name)
        setattr(details, "configuration_id", configuration_id)
        if (
            getattr(details, "shape_name", None) == shape_name
            and getattr(details, "configuration_id", None) == configuration_id
        ):
            return details
        errors.append("setattr did not persist shape_name/configuration_id")
    except (AttributeError, TypeError, ValueError) as exc:
        errors.append(f"setattr: {exc}")

    raise PayloadError(
        "Installed OCI SDK rejected the MySQL shape update strategy. "
        f"Details: {'; '.join(errors)}"
    )


def _scale_database_family(resource_type: str, ocid: str, target_units: float, region: str):
    signer = _resource_principal_signer()
    database = oci.database.DatabaseClient(_client_config(region), signer=signer)

    if resource_type == "dbsystem":
        unit_count = _as_int_compute_units(target_units, resource_type)
        details = oci.database.models.UpdateDbSystemDetails(
            cpu_core_count=unit_count
        )
        return (
            database.update_db_system(db_system_id=ocid, update_db_system_details=details),
            {},
        )

    if resource_type == "cloudvmcluster":
        unit_count = _as_int_compute_units(target_units, resource_type)
        details = oci.database.models.UpdateCloudVmClusterDetails(
            cpu_core_count=unit_count
        )
        return (
            database.update_cloud_vm_cluster(
                cloud_vm_cluster_id=ocid, update_cloud_vm_cluster_details=details
            ),
            {},
        )

    if resource_type == "autonomousdatabase":
        details = oci.database.models.UpdateAutonomousDatabaseDetails(
            compute_count=target_units
        )
        return (
            database.update_autonomous_database(
                autonomous_database_id=ocid,
                update_autonomous_database_details=details,
            ),
            {},
        )

    raise PayloadError(
        f"Unsupported Database resource type '{resource_type}'. "
        "Supported for Database family: dbsystem, cloudvmcluster, autonomousdatabase"
    )


def _scale_mysql_family(resource_type: str, ocid: str, target_units: float, region: str):
    if resource_type != "mysqldbsystem":
        raise PayloadError(f"Unsupported MySQL resource type '{resource_type}'")

    signer = _resource_principal_signer()
    mysql = _mysql_db_system_client(region, signer)
    mysql_shape_client = _mysql_mysqlaas_client(region, signer)
    unit_count = _as_int_compute_units(target_units, resource_type)

    model = oci.mysql.models.UpdateDbSystemDetails
    db_system = mysql.get_db_system(db_system_id=ocid).data
    shape_name, current_shape_name, current_shape_cpu_count = _resolve_mysql_shape_name(
        mysql_shape_client, db_system, unit_count
    )
    if current_shape_name and shape_name == current_shape_name:
        current_units_text = (
            f" ({int(current_shape_cpu_count)} OCPU)"
            if current_shape_cpu_count is not None
            else ""
        )
        raise PayloadError(
            "Requested MySQL compute resolves to the current shape "
            f"'{current_shape_name}'{current_units_text}; no resize is needed"
        )
    configuration_id = _resolve_mysql_configuration_id(
        mysql_shape_client, db_system, shape_name
    )
    details = _build_mysql_update_details(model, shape_name, configuration_id)
    return (
        mysql.update_db_system(db_system_id=ocid, update_db_system_details=details),
        {
            "current_shape_name": current_shape_name,
            "target_shape_name": shape_name,
            "target_configuration_id": configuration_id,
        },
    )


def _scale_resource(resource_type: str, ocid: str, target_units: float, region: str):
    if resource_type in {"dbsystem", "cloudvmcluster", "autonomousdatabase"}:
        return _scale_database_family(resource_type, ocid, target_units, region)

    if resource_type == "mysqldbsystem":
        return _scale_mysql_family(resource_type, ocid, target_units, region)

    raise PayloadError(
        f"Unsupported resource type '{resource_type}'. "
        "Expected one of: dbsystem, cloudvmcluster, autonomousdatabase, mysqldbsystem"
    )


def handler(ctx, data: io.BytesIO = None):
    try:
        parsed = _parse_json_payload(data)
        db_system_ocid = parsed["db_system_ocid"]
        target_compute_units = parsed["target_compute_units"]

        resource_type, region_token = _parse_ocid(db_system_ocid)
        region_identifier = _resolve_region_identifier(region_token)

        operation, metadata = _scale_resource(
            resource_type=resource_type,
            ocid=db_system_ocid,
            target_units=target_compute_units,
            region=region_identifier,
        )

        out = {
            "status": "accepted",
            "resource_type": resource_type,
            "region_token": region_token,
            "region_identifier": region_identifier,
            "target_compute_units": target_compute_units,
            "work_request_id": _work_request_id(operation),
        }
        out.update(metadata)

        return response.Response(
            ctx,
            response_data=json.dumps(out),
            headers={"Content-Type": "application/json"},
            status_code=202,
        )

    except PayloadError as exc:
        return response.Response(
            ctx,
            response_data=json.dumps({"status": "error", "message": str(exc)}),
            headers={"Content-Type": "application/json"},
            status_code=400,
        )

    except oci.exceptions.ServiceError as exc:
        body = {
            "status": "error",
            "message": "OCI service error",
            "service": getattr(exc, "service_code", getattr(exc, "target_service", "")),
            "code": getattr(exc, "code", ""),
            "opc_request_id": getattr(exc, "opc_request_id", ""),
            "details": getattr(exc, "message", str(exc)),
        }
        return response.Response(
            ctx,
            response_data=json.dumps(body),
            headers={"Content-Type": "application/json"},
            status_code=getattr(exc, "status", 500),
        )

    except Exception as exc:
        return response.Response(
            ctx,
            response_data=json.dumps(
                {"status": "error", "message": f"Unhandled error: {exc}"}
            ),
            headers={"Content-Type": "application/json"},
            status_code=500,
        )
