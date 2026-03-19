# OCI Function: Scale Database Compute

This function scales OCI database resources based on a JSON payload.

## Supported resource OCID types

- `ocid1.dbsystem...` (Base DB System)
- `ocid1.cloudvmcluster...` (ExaCS / ExaCC VM Clusters)
- `ocid1.autonomousdatabase...` (Autonomous Database family, including ATP/ADW variants)
- `ocid1.mysqldbsystem...` (MySQL HeatWave DB System)

## Payload format

```json
{
  "db_system_ocid": "ocid1.dbsystem.oc1.iad...",
  "target_compute_units": 8
}
```

- `db_system_ocid`: Target database resource OCID.
- `target_compute_units`: Number of OCPU/ECPU to set.

## Region detection

The function extracts the region token from the OCID (for example `iad`) and converts it to an OCI region identifier (for example `us-ashburn-1`) before calling APIs.

## Notes

- `dbsystem` and `cloudvmcluster` use integer `cpu_core_count`.
- `autonomousdatabase` uses `compute_count` (supports fractional values where applicable).
- `mysqldbsystem` uses integer compute values. If the OCI SDK supports direct `cpu_core_count` updates, the function uses that. Otherwise it resolves a matching MySQL `shape_name` for the requested OCPU count and updates the DB System with that shape.
- For MySQL, the requested compute value must match an available shape in the DB System's compartment and availability domain.
- For MySQL shape changes, the function also resolves and sends a compatible `configuration_id`, because OCI requires both `shape_name` and `configuration_id` in the update request.
- For MySQL High Availability DB Systems, the function selects an HA-compatible configuration for the target shape. OCI default HA configurations use an `HA` suffix in the configuration name.

## Requirements

### Local tools

- OCI CLI installed and configured (`oci setup config`)
- Fn Project CLI installed (`fn version`)
- Docker running locally (required by `fn deploy`)
- Access to an OCI tenancy with Functions service enabled
- OCI Python SDK version resolved from `requirements.txt` during build. This project now requires `oci>=2.166.0`.

### OCI resources

- Compartment where Function and Application will be created
- OCI Registry (OCIR) access to push function image
- Network/subnet setup required by your Functions application (public/private as per your environment)

### IAM requirements (minimum)

Create a dynamic group for the function, for example:

```text
ALL {resource.type = 'fnfunc', resource.compartment.id = '<compartment_ocid>'}
```

Add policies (scope can be `tenancy` or specific compartment):

- `Allow dynamic-group <dg-name> to manage database-family in tenancy`
- `Allow dynamic-group <dg-name> to manage mysql-family in tenancy`

The user/group deploying the function also needs permissions to manage:

- Functions application/function
- Container Registry repositories/images

## Deployment Process

### 1. Authenticate Fn CLI to OCI

```bash
fn update context provider oracle
fn update context oracle.compartment-id <compartment_ocid>
fn update context api-url https://functions.<region>.oci.oraclecloud.com
```

### 2. Login to OCIR (for image push)

```bash
docker login <region-key>.ocir.io
```

Use:
- Username: `<tenancy-namespace>/<oci-username>`
- Password: OCI Auth Token (not console password)

### 3. Create a Functions application (one-time)

```bash
fn list apps
fn create app <app-name> --annotation oracle.com/oci/subnetIds='["<subnet_ocid>"]'
```

If your app already exists, skip creation.

### 4. Deploy the function

From this project directory:

```bash
fn -v deploy --app <app-name>
```

This builds from `func.yaml`, pushes image to OCIR, and updates the function.

### 5. Invoke and test

```bash
echo '{"db_system_ocid":"ocid1.autonomousdatabase.oc1.iad.xyz","target_compute_units":4}' | fn invoke oci-scale-db-system oci-db-scaler

```

Expected response is JSON with `status: accepted` plus resource/region/work-request details.

## Basic payload examples

Autonomous DB:

```json
{"db_system_ocid":"ocid1.autonomousdatabase.oc1.iad...","target_compute_units":4}
```

Base DB System:

```json
{"db_system_ocid":"ocid1.dbsystem.oc1.iad...","target_compute_units":8}
```
