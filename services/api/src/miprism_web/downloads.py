"""Stream an authorized package in the Runner's portable archive format."""

from zipfile import ZIP_STORED, ZipFile

from fastapi.responses import StreamingResponse
from miprism.protocol.chunks import chunk_name
from miprism.protocol.package import INDEX

from miprism_web.errors import Problem


class ZipOutput:
    def __init__(self):
        self.buffer = bytearray()

    def write(self, data):
        self.buffer.extend(data)
        return len(data)

    def flush(self):
        pass

    def drain(self):
        data = bytes(self.buffer)
        self.buffer.clear()
        return data


def portable(store, bundle_id, blobs):
    output = ZipOutput()
    with ZipFile(output, "w", ZIP_STORED) as archive:
        members = [("index", bundle_id, INDEX)]
        members.extend(("blob", key, "blobs/" + chunk_name(key)) for key in blobs)
        for kind, key, filename in members:
            with store.open(kind, key) as source, archive.open(filename, "w") as member:
                while block := source.read(64 * 1024):
                    member.write(block)
                    yield output.drain()
            if output.buffer:
                yield output.drain()
    if output.buffer:
        yield output.drain()


def package_response(store, package, chunks):
    bundle_id = package["bundle_id"]
    if len(chunks) != package["blobs"] or store.size("index", bundle_id) != package["index_bytes"]:
        raise Problem(503, "storage_integrity", "The authorized package is missing stored members.")
    for row in chunks:
        if store.size("blob", row["sha256"]) != row["stored_bytes"]:
            raise Problem(503, "storage_integrity", "An authorized block differs from its stored size.")
    filename = bundle_id.removeprefix("sha256:") + ".miprism-package.zip"
    return StreamingResponse(portable(store, bundle_id, [row["sha256"] for row in chunks]),
                             media_type="application/zip", headers={
                                 "Content-Disposition": f'attachment; filename="{filename}"',
                                 "X-Bundle-ID": bundle_id, "X-Index-SHA256": package["index_sha256"],
                             })


def stream_file(store, kind, key, size, filename, sha256):
    if store.size(kind, key) != size:
        raise Problem(503, "storage_integrity", "The published file differs from its stored size.")

    def content():
        with store.open(kind, key) as handle:
            while block := handle.read(128 * 1024):
                yield block

    return StreamingResponse(content(), media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Content-Length": str(size), "X-Archive-SHA256": sha256,
    })
