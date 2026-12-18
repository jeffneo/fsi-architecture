"""T16 live check DAG: the graph load's four steps as no-op tasks (node loads, edge loads, reconciliation,
publication). conf {"dataset", "watermark"} partitions each run; conf {"failReconcile": true} makes the check fail."""

from airflow.sdk import dag, get_current_context, task


@dag(dag_id="t16_graph_load", schedule=None, catchup=False, tags=["t16"])
def t16_graph_load():
    @task
    def load_nodes():
        return "nodes"

    @task
    def load_edges():
        return "edges"

    @task
    def reconcile():
        if (get_current_context()["dag_run"].conf or {}).get("failReconcile"):
            raise ValueError("reconciliation failed")

    @task
    def publish():
        return "published"

    load_nodes() >> load_edges() >> reconcile() >> publish()


t16_graph_load()
