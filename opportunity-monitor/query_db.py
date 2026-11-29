import sqlite3

try:
    conn = sqlite3.connect('data/opportunities.db')
    cursor = conn.cursor()

    # Query 1
    print('=== QUERY 1: Countries by Count ===')
    cursor.execute('SELECT DISTINCT country, COUNT(*) as count FROM opportunities GROUP BY country ORDER BY count DESC LIMIT 50')
    for row in cursor.fetchall():
        print(f'{row[0]}: {row[1]}')

    # Query 2
    print('\n=== QUERY 2: Total Opportunities ===')
    cursor.execute('SELECT COUNT(*) FROM opportunities')
    print(f'Total: {cursor.fetchone()[0]}')

    # Query 3
    print('\n=== QUERY 3: Sample Titles and Descriptions ===')
    cursor.execute('SELECT title, description FROM opportunities LIMIT 5')
    for i, (title, desc) in enumerate(cursor.fetchall(), 1):
        print(f'\nSample {i}:')
        title_display = title[:100] + '...' if len(title) > 100 else title
        print(f'Title: {title_display}')
        if desc:
            desc_display = desc[:200] + '...' if len(desc) > 200 else desc
            print(f'Description: {desc_display}')
        else:
            print('Description: N/A')

    conn.close()
except Exception as e:
    print(f'Error: {e}')
