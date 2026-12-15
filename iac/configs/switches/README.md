# Switch Running Configurations

Локальные дампы конфигураций коммутаторов (`sw-iep.cfg`, `sw-int-01.cfg`).
Файлы `*.cfg` исключены из git, так как содержат хэши паролей и SNMP-ключи.

Снять актуальные дампы или проверить дрифт:

    sudo -iu ansible bash -c 'cd /opt/pmi/iac && ansible-playbook ops_switches_backup.yml'
    sudo -iu ansible bash -c 'cd /opt/pmi/iac && ansible-playbook ops_switches_backup.yml --check --diff'
