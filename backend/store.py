"""Storage for queue data and decisions: S3 in AWS, a local folder in dev.

Key layout (same in both stores):
  queues/<q>/queue.json                  queue settings
  queues/<q>/records.json                records to screen, in display order
  queues/<q>/decisions/<sub>/<rid>.json  one object per reviewer decision
  queues/<q>/final/<rid>.json            reconciled decision
  queues/<q>/design_aid/<name>/<rid>.json classifications kept for research design, never ratings
  audit/<q>/<timestamp>-<sub>-<rid>.json append-only event log
"""
import json
import os
from concurrent.futures import ThreadPoolExecutor


class LocalStore:
    def __init__(self, root):
        self.root = os.path.abspath(root)

    def _path(self, key):
        p = os.path.abspath(os.path.join(self.root, key))
        if not p.startswith(self.root + os.sep):
            raise ValueError("bad key")
        return p

    def get_json(self, key, default=None):
        try:
            with open(self._path(key), encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return default

    def put_json(self, key, obj):
        p = self._path(key)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False)
        os.replace(tmp, p)

    def list_keys(self, prefix):
        base = self._path(prefix.rstrip("/") + "/x")[:-2]
        out = []
        for dirpath, _, files in os.walk(base):
            for fn in files:
                if fn.endswith(".tmp"):
                    continue
                full = os.path.join(dirpath, fn)
                out.append(os.path.relpath(full, self.root).replace(os.sep, "/"))
        return sorted(out)

    def get_many(self, keys):
        return {k: self.get_json(k) for k in keys}

    def delete(self, key):
        try:
            os.remove(self._path(key))
        except FileNotFoundError:
            pass

    def put_bytes(self, key, data):
        p = self._path(key)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p + ".tmp", "wb") as f:
            f.write(data)
        os.replace(p + ".tmp", p)

    def get_bytes(self, key, default=None):
        try:
            with open(self._path(key), "rb") as f:
                return f.read()
        except FileNotFoundError:
            return default

    def get_text(self, key, default=None):
        try:
            with open(self._path(key), encoding="utf-8") as f:
                return f.read()
        except FileNotFoundError:
            return default


class S3Store:
    def __init__(self, bucket):
        import boto3
        self.bucket = bucket
        self.s3 = boto3.client("s3")

    def get_json(self, key, default=None):
        try:
            r = self.s3.get_object(Bucket=self.bucket, Key=key)
        except self.s3.exceptions.NoSuchKey:
            return default
        return json.loads(r["Body"].read())

    def put_json(self, key, obj):
        self.s3.put_object(Bucket=self.bucket, Key=key,
                           Body=json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                           ContentType="application/json")

    def put_bytes(self, key, data):
        self.s3.put_object(Bucket=self.bucket, Key=key, Body=data)

    def get_bytes(self, key, default=None):
        try:
            return self.s3.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except self.s3.exceptions.NoSuchKey:
            return default

    def delete(self, key):
        # versioned bucket: this adds a delete marker; earlier versions stay recoverable
        self.s3.delete_object(Bucket=self.bucket, Key=key)

    def list_keys(self, prefix):
        keys, token = [], None
        while True:
            kw = {"Bucket": self.bucket, "Prefix": prefix}
            if token:
                kw["ContinuationToken"] = token
            r = self.s3.list_objects_v2(**kw)
            keys += [o["Key"] for o in r.get("Contents", [])]
            if not r.get("IsTruncated"):
                return keys
            token = r["NextContinuationToken"]

    def get_many(self, keys):
        with ThreadPoolExecutor(max_workers=32) as ex:
            return dict(zip(keys, ex.map(self.get_json, keys)))

    def presign(self, key, seconds=3600):
        return self.s3.generate_presigned_url("get_object", Params={"Bucket": self.bucket, "Key": key}, ExpiresIn=seconds)


def from_env():
    if os.environ.get("DATA_BUCKET"):
        return S3Store(os.environ["DATA_BUCKET"])
    return LocalStore(os.environ.get("DATA_DIR", "data"))
