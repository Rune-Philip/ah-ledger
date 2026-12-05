"""Downloads Chart.js (the web page's chart library) while the Docker image is built,
and refuses it unless it matches the checksum of the official npm package."""
import hashlib
import io
import pathlib
import sys
import tarfile
import urllib.request

URL = "https://registry.npmjs.org/chart.js/-/chart.js-4.4.1.tgz"
SHA256 = "9ee0a0470ab0888f95f2cd380b219c9e31a0a64a8356cea970f49bbfa829fd83"

target = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "app/static")
data = urllib.request.urlopen(URL, timeout=120).read()
if hashlib.sha256(data).hexdigest() != SHA256:
    sys.exit("Chart.js download does not match the expected checksum; refusing to use it.")
with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
    (target / "chart.umd.min.js").write_bytes(tar.extractfile("package/dist/chart.umd.js").read())
    (target / "chart.js-LICENSE.md").write_bytes(tar.extractfile("package/LICENSE.md").read())
print("Chart.js 4.4.1 installed in", target)
