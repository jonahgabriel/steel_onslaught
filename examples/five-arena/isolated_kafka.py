"""Start a disposable single-node KRaft cluster for the optional Steel transport proof."""

import os
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from socket import socket
from tempfile import TemporaryDirectory


def _settings(directory):
    with socket() as edge, socket() as controller:
        edge.bind(("127.0.0.1", 0))
        controller.bind(("127.0.0.1", 0))
        endpoint = f"127.0.0.1:{edge.getsockname()[1]}"
        quorum = f"127.0.0.1:{controller.getsockname()[1]}"
    path = directory / "server.properties"
    path.write_text(
        f"""process.roles=broker,controller
node.id=1
controller.quorum.voters=1@{quorum}
listeners=PLAINTEXT://{endpoint},CONTROLLER://{quorum}
advertised.listeners=PLAINTEXT://{endpoint}
inter.broker.listener.name=PLAINTEXT
controller.listener.names=CONTROLLER
listener.security.protocol.map=CONTROLLER:PLAINTEXT,PLAINTEXT:PLAINTEXT
log.dirs={directory}/data
num.partitions=1
offsets.topic.replication.factor=1
transaction.state.log.replication.factor=1
transaction.state.log.min.isr=1
auto.create.topics.enable=false
""",
        encoding="utf-8",
    )
    return path, endpoint


def _initialize(endpoint, cluster_id, topics):
    from confluent_kafka.admin import AdminClient, NewTopic

    admin = AdminClient({"bootstrap.servers": endpoint, "log_level": 0})
    info = admin.list_topics(timeout=8)
    if (
        info.cluster_id != cluster_id
        or set(info.brokers) != {1}
        or info.brokers[1].host != "127.0.0.1"
        or info.brokers[1].port != int(endpoint.split(":")[1])
    ):
        raise RuntimeError("Refusing to create topics on a different cluster")
    futures = admin.create_topics([NewTopic(name, 1, 1) for name in topics], request_timeout=10)
    for future in futures.values():
        future.result(timeout=12)


@contextmanager
def isolated_broker(home, topics):
    """Only run the distribution explicitly supplied by the operator, on loopback."""
    commands = Path(home).resolve(strict=True) / "bin"
    storage = commands / "kafka-storage.sh"
    with TemporaryDirectory(prefix="steel-kraft-") as tmp:
        directory = Path(tmp)
        conf, endpoint = _settings(directory)
        env = {k: os.environ[k] for k in ("JAVA_HOME", "PATH", "HOME") if k in os.environ}
        env.update(LOG_DIR=str(directory / "logs"), KAFKA_HEAP_OPTS="-Xms256m -Xmx512m")
        cluster = subprocess.check_output(
            [storage, "random-uuid"], text=True, env=env, timeout=20, cwd=directory
        ).strip()
        subprocess.run(
            [storage, "format", "-t", cluster, "-c", conf],
            env=env,
            cwd=directory,
            timeout=30,
            check=True,
            stdout=subprocess.DEVNULL,
        )
        log = directory / "startup.log"
        with log.open("w") as output:
            process = subprocess.Popen(
                [commands / "kafka-server-start.sh", conf],
                env=env,
                cwd=directory,
                stdout=output,
                stderr=subprocess.STDOUT,
            )
            try:
                deadline = time.monotonic() + 45
                while "Kafka Server started" not in log.read_text(errors="replace"):
                    if process.poll() is not None or time.monotonic() > deadline:
                        raise RuntimeError(
                            f"Broker failed to start: {log.read_text(errors='replace')[-800:]}"
                        )
                    time.sleep(0.15)
                _initialize(endpoint, cluster, topics)
                yield endpoint
            finally:
                if process.poll() is None:
                    process.terminate()
                try:
                    process.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
