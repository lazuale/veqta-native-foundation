import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True
    dependencies = [migrations.swappable_dependency(settings.AUTH_USER_MODEL), ('catalogs', '0001_initial'), ('documents', '0001_initial')]
    operations = [
        migrations.CreateModel(
            name='OperationKind',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('code', models.CharField(max_length=64, unique=True, verbose_name='Код')),
                ('name', models.CharField(max_length=255, verbose_name='Вид операции')),
                ('is_active', models.BooleanField(default=True, verbose_name='Активен')),
            ],
            options={
                'verbose_name': 'вид операции',
                'verbose_name_plural': 'Виды операций',
            },
        ),
        migrations.CreateModel(
            name='Work',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('description', models.TextField(blank=True, verbose_name='Пояснение')),
                ('status', models.CharField(choices=[('open', 'Открыта'), ('completed', 'Завершена'), ('cancelled', 'Отменена')], default='open', max_length=12, verbose_name='Состояние')),
                ('priority', models.CharField(choices=[('normal', 'Обычный'), ('high', 'Высокий'), ('critical', 'Критический')], default='normal', max_length=8, verbose_name='Приоритет')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('due_date', models.DateField(blank=True, null=True, verbose_name='Срок')),
                ('period_start', models.DateField(blank=True, null=True, verbose_name='Период с')),
                ('period_end', models.DateField(blank=True, null=True, verbose_name='Период по')),
                ('next_check_at', models.DateTimeField(blank=True, null=True, verbose_name='Следующий контроль')),
                ('assignee', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='assigned_works', to=settings.AUTH_USER_MODEL, verbose_name='Ответственный')),
                ('creator', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='created_works', to=settings.AUTH_USER_MODEL)),
                ('direction', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='catalogs.direction', verbose_name='Направление')),
                ('operation_kind', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='activity.operationkind', verbose_name='Вид операции')),
                ('organizations', models.ManyToManyField(blank=True, to='catalogs.organization', verbose_name='Организации')),
                ('sites', models.ManyToManyField(blank=True, to='catalogs.site', verbose_name='Участки')),
            ],
            options={
                'permissions': [('manage_work', 'Управлять работами департамента'), ('read_control', 'Просматривать управленческий контроль')],
            },
        ),
        migrations.CreateModel(
            name='Request',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('recipient', models.CharField(max_length=255, verbose_name='Кому')),
                ('subject', models.TextField(verbose_name='Предмет')),
                ('sent_on', models.DateField(blank=True, null=True, verbose_name='Дата отправки')),
                ('sent_at', models.DateTimeField(blank=True, null=True, verbose_name='Момент отправки')),
                ('due_date', models.DateField(verbose_name='Срок ответа')),
                ('status', models.CharField(choices=[('pending', 'Ожидает ответа'), ('fulfilled', 'Ответ получен'), ('cancelled', 'Отменён')], default='pending', max_length=12)),
                ('next_check_at', models.DateTimeField(blank=True, null=True, verbose_name='Следующий контроль')),
                ('created_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ('work', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='requests', to='activity.work')),
            ],
        ),
        migrations.CreateModel(
            name='WorkDocument',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('purpose', models.CharField(choices=[('basis', 'Основание'), ('material', 'Материал'), ('result', 'Результат')], max_length=8, verbose_name='Назначение')),
                ('document', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='attachments', to='documents.document')),
                ('work', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='attachments', to='activity.work')),
            ],
        ),
        migrations.AddField(
            model_name='work',
            name='documents',
            field=models.ManyToManyField(related_name='works', through='activity.WorkDocument', to='documents.document'),
        ),
        migrations.CreateModel(
            name='WorkEntry',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('kind', models.CharField(choices=[('created', 'Регистрация'), ('edited', 'Изменение сведений'), ('assigned', 'Назначение'), ('note', 'Действие'), ('completed', 'Завершение'), ('cancelled', 'Отмена'), ('reopened', 'Возобновление'), ('requested', 'Запрос отправлен'), ('contact', 'Обращение'), ('partial', 'Частичный ответ'), ('fulfilled', 'Достаточный ответ'), ('late', 'Дополнение к закрытому запросу'), ('request_cancelled', 'Запрос отменён'), ('request_reopened', 'Исправлена достаточность ответа'), ('control', 'Изменение контроля'), ('attached', 'Документ прикреплён'), ('correction', 'Исправление')], max_length=24)),
                ('recorded_at', models.DateTimeField(auto_now_add=True)),
                ('occurred_on', models.DateField(blank=True, null=True)),
                ('occurred_at', models.DateTimeField(blank=True, null=True)),
                ('text', models.TextField(blank=True)),
                ('changes', models.JSONField(blank=True, default=dict)),
                ('actor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ('corrects', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='corrections', to='activity.workentry')),
                ('documents', models.ManyToManyField(blank=True, related_name='work_entries', to='documents.document')),
                ('request', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='entries', to='activity.request')),
                ('work', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='entries', to='activity.work')),
            ],
            options={
                'ordering': ['-id'],
            },
        ),
        migrations.AddConstraint(
            model_name='request',
            constraint=models.CheckConstraint(condition=models.Q(('sent_on__isnull', True), ('sent_at__isnull', True), _connector='OR'), name='request_occurrence_choice'),
        ),
        migrations.AddConstraint(
            model_name='request',
            constraint=models.CheckConstraint(condition=models.Q(('status__in', ['pending', 'fulfilled', 'cancelled'])), name='request_status_choice'),
        ),
        migrations.AddConstraint(
            model_name='request',
            constraint=models.CheckConstraint(condition=models.Q(('status', 'pending'), ('next_check_at__isnull', True), _connector='OR'), name='request_closed_no_attention'),
        ),
        migrations.AddConstraint(
            model_name='workdocument',
            constraint=models.UniqueConstraint(fields=('work', 'document', 'purpose'), name='work_document_purpose_unique'),
        ),
        migrations.AddConstraint(
            model_name='workdocument',
            constraint=models.CheckConstraint(condition=models.Q(('purpose__in', ['basis', 'material', 'result'])), name='work_document_purpose_choice'),
        ),
        migrations.AddConstraint(
            model_name='work',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('period_end__isnull', True), ('period_start__isnull', True)), models.Q(('period_end__isnull', False), ('period_start__isnull', False), ('period_start__lte', models.F('period_end'))), _connector='OR'), name='work_period_pair'),
        ),
        migrations.AddConstraint(
            model_name='work',
            constraint=models.CheckConstraint(condition=models.Q(('status__in', ['open', 'completed', 'cancelled'])), name='work_status_choice'),
        ),
        migrations.AddConstraint(
            model_name='work',
            constraint=models.CheckConstraint(condition=models.Q(('priority__in', ['normal', 'high', 'critical'])), name='work_priority_choice'),
        ),
        migrations.AddConstraint(
            model_name='work',
            constraint=models.CheckConstraint(condition=models.Q(('status', 'open'), ('next_check_at__isnull', True), _connector='OR'), name='work_closed_no_attention'),
        ),
        migrations.AddConstraint(
            model_name='workentry',
            constraint=models.CheckConstraint(condition=models.Q(('occurred_on__isnull', True), ('occurred_at__isnull', True), _connector='OR'), name='work_entry_occurrence_choice'),
        ),
        migrations.AddConstraint(
            model_name='workentry',
            constraint=models.CheckConstraint(condition=models.Q(('kind__in', ['created', 'edited', 'assigned', 'note', 'completed', 'cancelled', 'reopened', 'requested', 'contact', 'partial', 'fulfilled', 'late', 'request_cancelled', 'request_reopened', 'control', 'attached', 'correction'])), name='work_entry_kind_choice'),
        ),
    ]
