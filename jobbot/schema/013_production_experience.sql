UPDATE settings SET value=json_insert(value,'$.production_tool_years',json('{}'))
    WHERE name='profile';
