from django.db import migrations, models


def update_agent_models(apps, schema_editor):
    Agent = apps.get_model('scanners', 'Agent')
    Agent.objects.filter(triage_model='gemini-2.5-pro').update(triage_model='gemini-3.5-flash')
    Agent.objects.filter(analysis_model='gemini-2.5-pro').update(analysis_model='gemini-3.5-flash')


def revert_agent_models(apps, schema_editor):
    Agent = apps.get_model('scanners', 'Agent')
    Agent.objects.filter(triage_model='gemini-3.5-flash').update(triage_model='gemini-2.5-pro')
    Agent.objects.filter(analysis_model='gemini-3.5-flash').update(analysis_model='gemini-2.5-pro')


class Migration(migrations.Migration):

    dependencies = [
        ('scanners', '0023_fix_schedule_defaults'),
    ]

    operations = [
        migrations.AlterField(
            model_name='agent',
            name='triage_model',
            field=models.CharField(max_length=100, default='gemini-3.5-flash'),
        ),
        migrations.AlterField(
            model_name='agent',
            name='analysis_model',
            field=models.CharField(max_length=100, default='gemini-3.5-flash'),
        ),
        migrations.RunPython(update_agent_models, revert_agent_models),
    ]
