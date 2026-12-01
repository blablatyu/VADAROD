from django.db import migrations


def add_demo_contacts(apps, schema_editor):
    database = schema_editor.connection.alias
    clients = apps.get_model("banking", "Client").objects.using(database)
    counterparties = apps.get_model("banking", "Counterparty").objects.using(database)
    additions = {20: ["CP-005", "CP-009", "CP-012"], 23: ["CP-002", "CP-004"], 33: ["CP-009", "CP-012"]}
    for client_id, ids in additions.items():
        client = clients.filter(pk=client_id).first()
        if client:
            client.counterparties.add(*counterparties.filter(pk__in=ids))


class Migration(migrations.Migration):
    dependencies = [("banking", "0002_banktransaction_purpose")]
    operations = [migrations.RunPython(add_demo_contacts, migrations.RunPython.noop)]
