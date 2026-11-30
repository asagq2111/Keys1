import pandas as pd
import numpy as np

# Загрузка данных
print("Загрузка данных...")
df = pd.read_csv('students.csv')

# Преобразование Timestamp в datetime
df['Timestamp'] = pd.to_datetime(df['Timestamp'])

# Сортировка по процессу и порядку событий
df = df.sort_values(['ProcessInstanceId', 'EventIndex'])

print(f"Загружено {len(df)} событий из {df['ProcessInstanceId'].nunique()} процессов")

# Список для хранения аномалий
anomalies = []

# Группируем по ProcessInstanceId для анализа каждого процесса
print("\nАнализ процессов...")
for process_id, group in df.groupby('ProcessInstanceId'):
    events = group.sort_values('EventIndex')

    # Получаем тип заявки для этого процесса
    request_type = events['RequestType'].dropna().iloc[0] if not events['RequestType'].dropna().empty else None

    # === ПРОВЕРКА 1: Юрист (legal) на не-contract заявках ===
    legal_events = events[events['Role'] == 'legal']
    if not legal_events.empty and request_type in ['standard', 'urgent']:
        anomalies.append({
            'ProcessInstanceId': process_id,
            'AnomalyType': 'Нарушение маршрута',
            'Explanation': f'Заявка типа {request_type} содержит этап "Проверка договора" с ролью legal, что предусмотрено только для типа contract'
        })

    # === ПРОВЕРКА 2: Неправильные роли на этапах ===
    # Проверка заявки должна выполняться specialist или system
    check_events = events[events['ActivityName'] == 'Проверка заявки']
    if not check_events.empty:
        roles = [str(r) for r in check_events['Role'].dropna().unique()]
        if roles and not all(r in ['specialist', 'system'] for r in roles):
            anomalies.append({
                'ProcessInstanceId': process_id,
                'AnomalyType': 'Нарушение ролей',
                'Explanation': f'Этап "Проверка заявки" выполнен ролями: {", ".join(roles)}, ожидается specialist или system'
            })

    # Согласование руководителем должно выполняться manager
    manager_events = events[events['ActivityName'] == 'Согласование руководителем']
    if not manager_events.empty:
        roles = [str(r) for r in manager_events['Role'].dropna().unique()]
        if roles and not all(r in ['manager', 'system'] for r in roles):
            anomalies.append({
                'ProcessInstanceId': process_id,
                'AnomalyType': 'Нарушение ролей',
                'Explanation': f'Этап "Согласование руководителем" выполнен ролями: {", ".join(roles)}, ожидается manager'
            })

    # Согласование бюджета должно выполняться finance
    budget_events = events[events['ActivityName'] == 'Согласование бюджета']
    if not budget_events.empty:
        roles = [str(r) for r in budget_events['Role'].dropna().unique()]
        if roles and not all(r in ['finance', 'system'] for r in roles):
            anomalies.append({
                'ProcessInstanceId': process_id,
                'AnomalyType': 'Нарушение ролей',
                'Explanation': f'Этап "Согласование бюджета" выполнен ролями: {", ".join(roles)}, ожидается finance'
            })

    # === ПРОВЕРКА 3: Подозрительно быстрое выполнение (< 60 секунд) ===
    task_completed = events[events['EventType'] == 'task_completed']
    for _, completed in task_completed.iterrows():
        task_id = completed['TaskId']
        if pd.isna(task_id):
            continue

        # Ищем соответствующее событие task_created
        created = events[(events['TaskId'] == task_id) & (events['EventType'] == 'task_created')]
        if not created.empty:
            duration = (completed['Timestamp'] - created.iloc[0]['Timestamp']).total_seconds()
            if 0 <= duration < 60:
                anomalies.append({
                    'ProcessInstanceId': process_id,
                    'AnomalyType': 'Подозрительная скорость',
                    'Explanation': f'Этап "{completed["ActivityName"]}" завершён за {int(duration)} секунд, что исключает реальную проверку данных'
                })

    # === ПРОВЕРКА 4: Исполнение без обязательных согласований ===
    execution_events = events[events['ActivityName'] == 'Исполнение заявки']
    if not execution_events.empty:
        # Проверяем наличие согласования руководителя
        has_manager_approval = events[
            (events['ActivityName'] == 'Согласование руководителем') &
            (events['Result'] == 'accept')
            ]
        if has_manager_approval.empty:
            anomalies.append({
                'ProcessInstanceId': process_id,
                'AnomalyType': 'Нарушение последовательности',
                'Explanation': 'Заявка перешла к исполнению без согласования руководителя'
            })

        # Проверяем наличие согласования бюджета
        has_budget_approval = events[
            (events['ActivityName'] == 'Согласование бюджета') &
            (events['Result'] == 'accept')
            ]
        if has_budget_approval.empty:
            anomalies.append({
                'ProcessInstanceId': process_id,
                'AnomalyType': 'Нарушение последовательности',
                'Explanation': 'Заявка перешла к исполнению без согласования бюджета'
            })

        # Для contract проверяем наличие проверки договора
        if request_type == 'contract':
            has_legal_check = events[events['ActivityName'] == 'Проверка договора']
            if has_legal_check.empty:
                anomalies.append({
                    'ProcessInstanceId': process_id,
                    'AnomalyType': 'Нарушение последовательности',
                    'Explanation': 'Договорная заявка (contract) перешла к исполнению без проверки договора юристом'
                })

    # === ПРОВЕРКА 5: Возврат без доработки ===
    return_events = events[events['Result'] == 'return']
    if not return_events.empty:
        # Проверяем, есть ли после возврата этап "Доработка заявки"
        for _, return_event in return_events.iterrows():
            return_index = return_event['EventIndex']
            subsequent_events = events[events['EventIndex'] > return_index]

            has_rework = subsequent_events[subsequent_events['ActivityName'] == 'Доработка заявки']
            if has_rework.empty:
                anomalies.append({
                    'ProcessInstanceId': process_id,
                    'AnomalyType': 'Нарушение процесса возврата',
                    'Explanation': 'Заявка была возвращена (return), но отсутствует этап "Доработка заявки"'
                })
                break  # Достаточно одной такой аномалии на процесс

# Создаём DataFrame с результатами
anomalies_df = pd.DataFrame(anomalies)

# Сохраняем в CSV
if not anomalies_df.empty:
    anomalies_df.to_csv('anomalies.csv', index=False, encoding='utf-8-sig')
    print(f"\n✓ Найдено {len(anomalies_df)} аномалий")
    print(f"✓ Результаты сохранены в anomalies.csv")

    # Статистика по типам аномалий
    print("\nСтатистика по типам аномалий:")
    print(anomalies_df['AnomalyType'].value_counts())

    # Примеры аномалий
    print("\nПримеры найденных аномалий:")
    print(anomalies_df.head(10).to_string(index=False))
else:
    print("\n✗ Аномалий не найдено")
    # Создаём пустой файл с заголовками
    pd.DataFrame(columns=['ProcessInstanceId', 'AnomalyType', 'Explanation']).to_csv(
        'anomalies.csv', index=False, encoding='utf-8-sig'
    )

print("\nГотово!")