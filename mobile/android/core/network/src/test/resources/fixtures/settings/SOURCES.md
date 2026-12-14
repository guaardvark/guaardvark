# Sources of the settings fixtures

Each file is the body the named function returns. install_counter_off.json is what a running machine answered to GET /api/settings/install_counter with counting never turned on; the other two are written from the service with values filled in.

| File | Source |
|---|---|
| install_counter_off.json | backend/api/settings_api.py:get_install_counter_route, backend/services/install_counter.py:status |
| install_counter_on_counted.json | backend/api/settings_api.py:set_install_counter_route, install_counter.py:set_enabled (count_now, _record) |
| install_counter_forget_refused.json | backend/api/settings_api.py:forget_install_counter_route, install_counter.py:forget (refused by check_outbound) |
