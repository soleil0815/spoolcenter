"""User-facing messages in English and German.

Code raises AppError (or a subclass) with a message key; the HTTP layer
renders it in the language the browser asked for.
"""

from __future__ import annotations

from typing import Any

LANGS = ("en", "de")

MESSAGES: dict[str, tuple[str, str]] = {
    # --- authentication ---
    "login_required": ("Please sign in.", "Bitte anmelden."),
    "csrf": ("Security token missing or expired. Please reload the page.",
             "Sicherheitstoken fehlt oder ist abgelaufen. Bitte Seite neu laden."),
    "foreign_origin": ("Request from a foreign origin rejected.", "Anfrage von fremder Herkunft abgelehnt."),
    "json_required": ("Please send JSON.", "Bitte JSON senden."),
    "too_many_attempts": ("Too many attempts. Please wait {seconds} seconds.",
                          "Zu viele Versuche. Bitte {seconds} Sekunden warten."),
    "bad_login": ("Wrong username or password.", "Benutzername oder Passwort falsch."),
    "setup_done": ("Setup has already been completed.", "Die Einrichtung ist bereits abgeschlossen."),
    "setup_code_wrong": ("The setup code is not correct.", "Der Einrichtungscode stimmt nicht."),
    "username_invalid": ("The username may only contain letters, digits and . _ - @.",
                         "Der Benutzername darf nur Buchstaben, Ziffern und . _ - @ enthalten."),
    "password_short": ("The password must be at least {n} characters long.",
                       "Das Passwort muss mindestens {n} Zeichen haben."),
    "password_long": ("The password is too long.", "Das Passwort ist zu lang."),
    "password_current_wrong": ("The current password is not correct.", "Das aktuelle Passwort stimmt nicht."),
    "password_ad": ("Passwords of AD accounts are changed in Active Directory.",
                    "Das Passwort von AD-Konten wird im Active Directory geändert."),
    "privacy_too_long": ("One of the texts is too long (at most {n} characters).",
                         "Einer der Texte ist zu lang (höchstens {n} Zeichen)."),
    "snmp_invalid": ("One of the SNMP entries is not valid.", "Eine der SNMP-Angaben ist ungültig."),
    "snmp_too_many": ("At most {n} communities and {n} users.", "Höchstens {n} Communitys und {n} Benutzer."),
    "snmp_user_missing": ("Enter the SNMP v3 user name.", "Bitte den Benutzernamen für SNMP v3 eintragen."),
    "snmp_user_twice": ("One SNMP v3 user is entered twice.", "Ein SNMP-v3-Benutzer ist doppelt eingetragen."),
    "snmp_priv_needs_auth": ("Encryption also needs an authentication method.",
                             "Für die Verschlüsselung braucht es auch ein Anmeldeverfahren."),
    "snmp_password_short": ("SNMP v3 user “{user}”: passwords need at least {n} characters.",
                            "SNMP-v3-Benutzer „{user}“: Passwörter brauchen mindestens {n} Zeichen."),
    "snmp_community_missing": ("Enter the community.", "Bitte die Community eintragen."),
    "snmp_no_answer": ("{host} does not answer to SNMP. Is SNMP switched on in the device, and do community or user match?",
                       "{host} antwortet nicht auf SNMP. Ist SNMP im Gerät eingeschaltet, und stimmen Community oder Benutzer?"),
    "mail_invalid": ("One of the e-mail settings is not valid.", "Eine der E-Mail-Einstellungen ist ungültig."),
    "mail_not_set": ("E-mail is not set up yet: save the settings first.",
                     "E-Mail ist noch nicht eingerichtet: Bitte erst speichern."),
    "mail_host_invalid": ("Enter the name or address of the mail server.", "Bitte Name oder Adresse des Mailservers eintragen."),
    "mail_address_invalid": ("“{address}” is not a valid e-mail address.", "„{address}“ ist keine gültige E-Mail-Adresse."),
    "mail_recipients": ("Enter one to {n} recipients.", "Bitte einen bis {n} Empfänger eintragen."),
    "mail_password_missing": ("Enter the password for the mail server.", "Bitte das Passwort für den Mailserver eintragen."),
    "mail_password_again": ("Server, user or encryption changed: please enter the password again.",
                            "Server, Benutzer oder Verschlüsselung geändert: Bitte das Passwort neu eintragen."),
    "mail_password_plain": ("A password is only sent over an encrypted connection: choose STARTTLS or TLS.",
                            "Ein Passwort wird nur verschlüsselt übertragen: Bitte STARTTLS oder TLS wählen."),
    "mail_untrusted": ("The certificate of the mail server is not trusted ({detail}). Check the server name, or switch off the "
                       "check for an internal server.",
                       "Dem Zertifikat des Mailservers wird nicht vertraut ({detail}). Prüfe den Servernamen, oder schalte die "
                       "Prüfung für einen internen Server ab."),
    "mail_login": ("The mail server refused user name or password.", "Der Mailserver lehnt Benutzername oder Passwort ab."),
    "mail_tls": ("No encrypted connection to the mail server: port and encryption do not match ({detail}).",
                 "Keine verschlüsselte Verbindung zum Mailserver: Port und Verschlüsselung passen nicht zusammen ({detail})."),
    "mail_refused": ("The mail server did not accept the message: {detail}", "Der Mailserver nimmt die Nachricht nicht an: {detail}"),
    "mail_unreachable": ("The mail server cannot be reached: {detail}", "Der Mailserver ist nicht erreichbar: {detail}"),
    "restore_mail_password": ("Taken over. Enter the password of the mail account again.",
                              "Übernommen. Bitte das Passwort des Mailkontos neu eintragen."),
    # --- CUPS / queues ---
    "cups_unreachable": ("CUPS is not reachable: {detail}", "CUPS ist nicht erreichbar: {detail}"),
    "cups_error": ("CUPS refused: {detail}", "CUPS hat abgelehnt: {detail}"),
    "cups_error_code": ("CUPS refused the request (code {code}).",
                        "CUPS hat die Anfrage abgelehnt (Code {code})."),
    "tool_timeout": ("{tool} did not answer in time.", "{tool} hat nicht rechtzeitig geantwortet."),
    "tool_missing": ("{tool} is not installed.", "{tool} ist nicht installiert."),
    "tool_failed": ("{tool} failed.", "{tool} ist fehlgeschlagen."),
    "queue_name_invalid": ("The queue name may only contain letters, digits, dot, hyphen and underscore "
                           "(max. 63 characters, no spaces).",
                           "Der Warteschlangenname darf nur Buchstaben, Ziffern, Punkt, Binde- und "
                           "Unterstrich enthalten (max. 63 Zeichen, keine Leerzeichen)."),
    "display_invalid": ("The display name may contain letters, digits, spaces and . ( ) + & - "
                        "(max. 80 characters).",
                        "Der Anzeigename darf Buchstaben, Ziffern, Leerzeichen und . ( ) + & - "
                        "enthalten (max. 80 Zeichen)."),
    "location_invalid": ("The location contains invalid characters.", "Der Standort enthält ungültige Zeichen."),
    "driver_unknown": ("Unknown driver.", "Unbekannter Treiber."),
    "driver_not_found": ("This driver is not installed on the server.",
                         "Dieser Treiber ist auf dem Server nicht installiert."),
    "everywhere_needs_ipp": ("Driverless (IPP Everywhere) only works with an IPP printer.",
                             "Treiberlos (IPP Everywhere) geht nur mit einem IPP-Drucker."),
    "queue_exists": ("A queue with this name already exists.", "Eine Warteschlange mit diesem Namen gibt es schon."),
    "queue_not_found": ("Queue not found.", "Warteschlange nicht gefunden."),
    "queue_missing": ("Queue {name} does not exist.", "Warteschlange {name} gibt es nicht."),
    "ad_not_configured": ("The Active Directory is not set up, or without a service account (Settings → Active "
                          "Directory).",
                          "Das Active Directory ist nicht eingerichtet oder ohne Dienstkonto (Einstellungen → "
                          "Active Directory)."),
    "ad_unreachable": ("The Active Directory could not be reached.", "Das Active Directory ist nicht erreichbar."),
    "ad_unencrypted": ("Only encrypted connections to the Active Directory: LDAPS, StartTLS or Kerberos.",
                       "Nur verschlüsselte Verbindungen zum Active Directory: LDAPS, StartTLS oder Kerberos."),
    "ad_bind_failed": ("The account could not sign in to the Active Directory (name or password wrong?).",
                       "Das Konto konnte sich nicht am Active Directory anmelden (Name oder Passwort falsch?)."),
    "ad_clock_skew": ("Kerberos refuses: the clock of this server differs from the domain controller by more than "
                      "5 minutes.",
                      "Kerberos lehnt ab: Die Uhr dieses Servers weicht um mehr als 5 Minuten vom "
                      "Domänencontroller ab."),
    "ad_kerberos_missing": ("Kerberos tools are missing in this image (kinit, ldapsearch).",
                            "In diesem Image fehlen die Kerberos-Werkzeuge (kinit, ldapsearch)."),
    "ad_kerberos_names": ("Kerberos needs the full names of the domain controllers (e.g. dc1.company.local), "
                          "not IP addresses, and the domain.",
                          "Kerberos braucht die vollen Namen der Domänencontroller (z. B. dc1.firma.local), "
                          "keine IP-Adressen, und die Domäne."),
    "ad_hosts_invalid": ("Enter one to ten domain controllers (names or addresses, optionally with :port).",
                         "Bitte einen bis zehn Domänencontroller eintragen (Namen oder Adressen, optional mit :Port)."),
    "ad_mode_invalid": ("Choose LDAPS, StartTLS or Kerberos.", "Bitte LDAPS, StartTLS oder Kerberos wählen."),
    "ad_domain_invalid": ("Enter the domain like company.local.", "Bitte die Domäne wie firma.local eintragen."),
    "ad_env": ("The Active Directory is set up in the .env (LDAP_URL …); change it there.",
               "Das Active Directory ist in der .env eingerichtet (LDAP_URL …); bitte dort ändern."),
    "ad_ca_invalid": ("Not a certificate in PEM format (-----BEGIN CERTIFICATE-----).",
                      "Kein Zertifikat im PEM-Format (-----BEGIN CERTIFICATE-----)."),
    "ad_tls_untrusted": ("The certificate of the domain controller is not trusted: store the certificate of your "
                         "certificate authority, or switch off the check.",
                         "Dem Zertifikat des Domänencontrollers wird nicht vertraut: das Zertifikat eurer "
                         "Zertifizierungsstelle hinterlegen oder die Prüfung abschalten."),
    "ad_ca_kerberos": ("With Kerberos no certificate is needed.", "Mit Kerberos braucht es kein Zertifikat."),
    "ad_starttls_refused": ("The domain controller refused StartTLS – it has no certificate yet. Use Kerberos, or give the "
                            "domain controller a certificate.",
                            "Der Domänencontroller lehnt StartTLS ab – er hat noch kein Zertifikat. Kerberos nehmen "
                            "oder dem Domänencontroller ein Zertifikat geben."),
    "ad_ca_fetch_failed": ("The domain controllers present certificates that cannot be checked together. Store the "
                           "certificate of your certificate authority as a file.",
                           "Die Domänencontroller zeigen Zertifikate, die sich nicht gemeinsam prüfen lassen. Bitte das "
                           "Zertifikat eurer Zertifizierungsstelle als Datei hinterlegen."),
    "ad_dn_invalid": ("Not an OU of this domain.", "Keine OU dieser Domäne."),
    "ad_too_many_ous": ("At most {max} OUs.", "Höchstens {max} OUs."),
    "group_invalid": ("“{group}” is not a valid AD group name. Enter the group name only (pre-Windows 2000 "
                      "name, without domain), separated by commas; not allowed: \\ / \" [ ] : ; | = + * ? < > @",
                      "„{group}“ ist kein gültiger Name einer AD-Gruppe. Bitte nur den Gruppennamen eintragen "
                      "(Prä-Windows-2000-Name, ohne Domäne), mehrere durch Kommas getrennt; nicht erlaubt: "
                      "\\ / \" [ ] : ; | = + * ? < > @"),
    "group_too_many": ("At most {max} AD groups per printer.", "Höchstens {max} AD-Gruppen je Drucker."),
    "display_duplicate": ("“{first}” and “{second}” have the same display name “{display}”. Windows names "
                          "printers by it: please rename one of them or select only one.",
                          "„{first}“ und „{second}“ haben denselben Anzeigenamen „{display}“. Windows benennt "
                          "Drucker danach: Bitte einem einen anderen Namen geben oder nur einen auswählen."),
    "value_invalid": ("Invalid value for {field}.", "Ungültiger Wert für {field}."),
    "action_unknown": ("Unknown action.", "Unbekannte Aktion."),
    "job_invalid": ("Invalid job number.", "Ungültige Auftragsnummer."),
    "same_queue": ("Source and target are the same.", "Quelle und Ziel sind gleich."),
    "no_testpage": ("No test page found.", "Keine Testseite gefunden."),
    "ppd_failed": ("The printer does not provide everything needed for driverless printing. "
                   "Some printers (e.g. smaller Lexmark models) only do so with AirPrint switched on – check "
                   "its web interface. Otherwise choose “PostScript” or a driver by model.",
                   "Der Drucker liefert nicht alle Angaben für den treiberlosen Betrieb. "
                   "Manche Drucker (z. B. kleinere Lexmark-Modelle) tun das nur mit eingeschaltetem AirPrint – "
                   "bitte in seiner Weboberfläche nachsehen. Sonst „PostScript“ oder einen Treiber nach Modell "
                   "wählen."),
    "reread_failed": ("Nothing was changed, the printer keeps printing as before. Reading it again did not work because "
                      "it does not provide everything needed for driverless printing. Some printers (e.g. smaller "
                      "Lexmark models) only do so with AirPrint switched on: switch it on for the reading. After a "
                      "toner change this is not needed – choose “Query supply levels now” instead.",
                      "Es wurde nichts geändert, der Drucker druckt weiter wie bisher. Das Einlesen ging nicht, weil er "
                      "nicht alle Angaben für den treiberlosen Betrieb liefert. Manche Drucker (z. B. kleinere "
                      "Lexmark-Modelle) tun das nur mit eingeschaltetem AirPrint: Schalte es zum Einlesen ein. Nach einem "
                      "Tonerwechsel brauchst du das nicht – nimm dann „Füllstände jetzt abfragen“."),
    "printer_unreachable": ("CUPS cannot reach the printer. Is it switched on and reachable on the network?",
                            "CUPS erreicht den Drucker nicht. Ist er eingeschaltet und im Netz erreichbar?"),
    "selection_invalid": ("Invalid selection.", "Ungültige Auswahl."),
    # --- devices ---
    "host_invalid": ("Invalid address. Please enter an IP address or host name.",
                     "Ungültige Adresse. Bitte IP-Adresse oder Hostnamen eingeben."),
    "port_invalid": ("Invalid port.", "Ungültiger Port."),
    "path_invalid": ("Invalid path.", "Ungültiger Pfad."),
    "file_no_driver": ("no driver is installed for exactly this model ({model}). Please enter \"uri\", \"driver\" and "
                       "\"ppd\" for it, or add it in the web interface.",
                       "Für genau dieses Modell ({model}) ist kein Treiber vorhanden. Bitte „uri“, „driver“ und „ppd“ "
                       "eintragen oder den Drucker in der Oberfläche anlegen."),
    "file_no_model": ("{address} answers on port 9100, but does not say what it is (SNMP switched off?). Please enter "
                      "\"uri\" and \"driver\" for it.",
                      "{address} antwortet auf Port 9100, sagt aber nicht, was es ist (SNMP ausgeschaltet?). Bitte "
                      "„uri“ und „driver“ eintragen."),
    "update_no_answer": ("GitHub does not answer. Does this server have access to the internet?",
                         "GitHub antwortet nicht. Darf dieser Server ins Internet?"),
    "search_net_invalid": ("“{net}” is not a network. Examples: 192.168.20.0/24 or 192.168.20.10-50.",
                           "„{net}“ ist kein Netz. Beispiele: 192.168.20.0/24 oder 192.168.20.10-50."),
    "search_net_missing": ("Please enter a network, e.g. 192.168.20.0/24.",
                           "Bitte ein Netz eintragen, z. B. 192.168.20.0/24."),
    "search_net_foreign": ("{net} is not a private network and does not belong to this server. Only your own "
                           "networks can be searched; a single printer there can be added by its address.",
                           "{net} ist kein privates Netz und gehört nicht zu diesem Server. Durchsuchen lassen "
                           "sich nur eigene Netze; ein einzelner Drucker dort lässt sich über seine Adresse anlegen."),
    "search_too_big": ("That is too much at once: at most {max} addresses (a /20 network). Please enter smaller "
                       "networks one after the other.",
                       "Das ist zu viel auf einmal: höchstens {max} Adressen (ein /20-Netz). Bitte kleinere Netze "
                       "nacheinander durchsuchen."),
    "search_running": ("A search is already running.", "Es läuft schon eine Suche."),
    "uri_unsupported": ("Address {uri} is not supported.", "Adresse {uri} wird nicht unterstützt."),
    "mac_raw_only": ("The selected printers are raw queues; Macs cannot set them up driverless. Give the "
                     "queue a driver (Edit printer) or add the printer on the Mac directly.",
                     "Die ausgewählten Drucker sind Rohdruck-Warteschlangen; Macs können sie nicht treiberlos "
                     "einrichten. Der Warteschlange einen Treiber geben (Drucker bearbeiten) oder den Drucker "
                     "am Mac direkt hinzufügen."),
    "testpage_raw": ("This queue passes print data to the printer unchanged (raw): a test page from the "
                     "server would come out as garbage. Print a test page from a computer instead.",
                     "Diese Warteschlange gibt die Druckdaten unverändert an den Drucker weiter (Rohdruck): "
                     "Eine Testseite vom Server käme als Zeichensalat heraus. Bitte eine Testseite von einem "
                     "Rechner aus drucken."),
    "probe_failed": ("The printer answers neither via IPP (port 631) nor raw printing (port 9100). "
                     "Is it switched on and is the address right?",
                     "Der Drucker antwortet weder per IPP (Port 631) noch per Rohdruck (Port 9100). "
                     "Ist er eingeschaltet und stimmt die Adresse?"),
    "probe_name_unknown": ("The name {host} is unknown (DNS). Check the spelling or enter the IP address.",
                           "Den Namen {host} kennt das DNS nicht. Bitte die Schreibweise prüfen oder die "
                           "IP-Adresse eingeben."),
    "probe_port_closed": ("Nothing answers at {host} on port {port}. Is the printer switched on and are address "
                          "and port right?",
                          "Unter {host} antwortet auf Port {port} nichts. Ist der Drucker eingeschaltet und "
                          "stimmen Adresse und Port?"),
    "probe_no_ipp": ("Port {port} at {host} is open, but no IPP printer answers there. For raw printing "
                     "(JetDirect) enter port 9100.",
                     "Port {port} bei {host} ist offen, aber dort antwortet kein IPP-Drucker. Für Rohdruck "
                     "(JetDirect) Port 9100 angeben."),
    # --- distribution / templates / backup ---
    "pick_printer": ("Please select at least one printer.", "Bitte mindestens einen Drucker auswählen."),
    "default_not_selected": ("The default printer must be one of the selected printers.",
                             "Der Standarddrucker muss zu den ausgewählten gehören."),
    "template_exists": ("A template with this name already exists.", "Eine Vorlage mit diesem Namen gibt es schon."),
    "template_not_found": ("Template not found.", "Vorlage nicht gefunden."),
    "not_a_backup": ("This is not a Spool Center backup.", "Das ist keine Spool-Center-Sicherung."),
    "not_found": ("Not found.", "Nicht gefunden."),
    "diag_busy": ("A diagnosis is already running. Please try again in a moment.",
                  "Es läuft bereits eine Diagnose. Bitte gleich noch einmal versuchen."),
    "forbidden": ("Access denied.", "Zugriff verweigert."),
    "cluster_standby": ("This server is on standby. Please make changes on the active server ({active}) – "
                        "they are copied here automatically.",
                        "Dieser Server ist im Standby. Änderungen bitte am aktiven Server ({active}) vornehmen – "
                        "sie werden automatisch hierher übertragen."),
    "cluster_not_ready": ("Redundancy: this server is not active right now ({state}). Changes are not possible.",
                          "Redundanz: Dieser Server ist gerade nicht aktiv ({state}). Änderungen sind nicht möglich."),
    "tls_off": ("HTTPS is switched off (WEB_HTTPS=false).", "HTTPS ist abgeschaltet (WEB_HTTPS=false)."),
    "tls_tool_failed": ("The certificate could not be processed.", "Das Zertifikat ließ sich nicht verarbeiten."),
    "tls_unreadable": ("The file could not be read.", "Die Datei ließ sich nicht lesen."),
    "tls_cert_unreadable": ("This is not a certificate (PEM or DER expected).",
                            "Das ist kein Zertifikat (PEM oder DER erwartet)."),
    "tls_key_unreadable": ("The private key could not be read – wrong password, or not a key file?",
                           "Der private Schlüssel ließ sich nicht lesen – falsches Passwort oder keine Schlüsseldatei?"),
    "tls_pfx_failed": ("The .pfx/.p12 file could not be opened – wrong password?",
                       "Die .pfx/.p12-Datei ließ sich nicht öffnen – falsches Passwort?"),
    "tls_key_mismatch": ("The private key does not belong to the certificate.",
                         "Der private Schlüssel gehört nicht zum Zertifikat."),
    "tls_expired": ("The certificate has expired.", "Das Zertifikat ist abgelaufen."),
    "cluster_already": ("Redundancy is already set up on this server. Remove it first.",
                        "Redundanz ist auf diesem Server schon eingerichtet. Bitte zuerst lösen."),
    "cluster_vip_invalid": ("Floating address invalid. Please enter a free IPv4 address with prefix, e.g. 192.168.0.250/24.",
                            "Gemeinsame Adresse ungültig. Bitte eine freie IPv4-Adresse mit Präfix angeben, z. B. 192.168.0.250/24."),
    "cluster_vip_own": ("That is this server's own address. The shared address must be an additional, free address.",
                        "Das ist die eigene Adresse dieses Servers. Die gemeinsame Adresse muss eine zusätzliche, freie Adresse sein."),
    "cluster_vip_other_net": ("The shared address must be in this server's network (this server: {own}).",
                              "Die gemeinsame Adresse muss im Netz dieses Servers liegen (dieser Server: {own})."),
    "cluster_name_invalid": ("Name: 1–40 characters a–z, 0–9 and -.", "Name: 1–40 Zeichen a–z, 0–9 und -."),
    "cluster_conf_invalid": ("Redundancy setting invalid.", "Redundanz-Einstellung ungültig."),
    "cluster_code_invalid": ("This is not a valid pairing code (it starts with SPC1-).",
                             "Das ist kein gültiger Kopplungscode (er beginnt mit SPC1-)."),
    "cluster_code_wrong": ("The master does not accept this code. Copy the current code from the master again.",
                           "Der Master nimmt diesen Code nicht an. Bitte den aktuellen Code noch einmal vom Master kopieren."),
    "cluster_address_invalid": ("Address invalid. Enter the master's IP address or host name, optionally with :port.",
                                "Adresse ungültig. Bitte die IP-Adresse oder den Namen des Masters angeben, optional mit :Port."),
    "cluster_address_unknown": ("The name {detail} cannot be resolved.", "Der Name {detail} lässt sich nicht auflösen."),
    "cluster_join_self": ("Enter the master's own address, not this server's and not the shared address.",
                          "Bitte die eigene Adresse des Masters angeben – nicht die dieses Servers und nicht die gemeinsame Adresse."),
    "cluster_other_net": ("Both servers and the shared address must be in the same network.",
                          "Beide Server und die gemeinsame Adresse müssen im selben Netz liegen."),
    "cluster_join_not_master": ("The server at this address is not a Spool Center master. Make it the master there first.",
                                "Der Server unter dieser Adresse ist kein Spool-Center-Master. Bitte ihn dort zuerst zum Master machen."),
    "cluster_already_paired": ("The master already has a standby. Create a new pairing code on the master to replace it.",
                               "Der Master hat schon einen Standby. Zum Ersetzen am Master einen neuen Kopplungscode erzeugen."),
    "cluster_not_master": ("Only the master can do this.", "Das geht nur am Master."),
    "cluster_not_standby": ("Only the standby can be made the master.", "Nur der Standby kann zum Master gemacht werden."),
    "cluster_unreachable": ("The partner server cannot be reached ({detail}).",
                            "Der Partner-Server ist nicht erreichbar ({detail})."),
    "cluster_refused": ("The partner server refused the request ({detail}).",
                        "Der Partner-Server hat die Anfrage abgelehnt ({detail})."),
    "cluster_bad_answer": ("The partner server gave an invalid answer ({detail}).",
                           "Der Partner-Server hat ungültig geantwortet ({detail})."),
    "cluster_partner_unpaired": ("The partner server is no longer paired with this server.",
                                 "Der Partner-Server ist nicht mehr mit diesem Server gekoppelt."),
    "cluster_clock": ("The clocks of the two servers differ by more than two minutes. Please check the time (NTP).",
                      "Die Uhren der beiden Server gehen mehr als zwei Minuten auseinander. Bitte die Zeit prüfen (NTP)."),
    "cluster_signature_wrong": ("Signature wrong – the servers do not have the same key.",
                                "Signatur falsch – die Server haben nicht denselben Schlüssel."),
    "cluster_signature_missing": ("Request incomplete.", "Anfrage unvollständig."),
    "cluster_replay": ("Request repeated – refused.", "Anfrage wiederholt – abgelehnt."),
    "cluster_not_partner": ("Request not from the partner server.", "Anfrage nicht vom Partner-Server."),
    "cluster_off": ("Redundancy is not set up.", "Redundanz ist nicht eingerichtet."),
    "restore_exists":("already exists, skipped", "gibt es schon, übersprungen"),
    "restore_ad_password": ("restored – please enter the password of the service account again",
                            "übernommen – bitte das Passwort des Dienstkontos neu eintragen"),
    "restore_ad_bad": ("not restored: the values in the file are not valid",
                       "nicht übernommen: Die Angaben in der Datei sind ungültig"),
    "restore_created": ("created", "angelegt"),
    # --- configuration file, API tokens, OpenID Connect ---
    "managed": ("This comes from the configuration file (CONFIG_FILE); change it there.",
                "Das kommt aus der Konfigurationsdatei (CONFIG_FILE); bitte dort ändern."),
    "token_invalid": ("The API token is not valid (any more).", "Das API-Token ist nicht (mehr) gültig."),
    "token_read_only": ("This API token may only read.", "Dieses API-Token darf nur lesen."),
    "token_not_here": ("Not possible with an API token – please use the web interface.",
                       "Mit einem API-Token nicht möglich – bitte die Weboberfläche nehmen."),
    "token_name_invalid": ("The name may contain letters, digits, spaces and . _ - (max. 40 characters); "
                           "the right is \"read\" or \"admin\".",
                           "Der Name darf Buchstaben, Ziffern, Leerzeichen und . _ - enthalten (max. 40 Zeichen); "
                           "das Recht ist „read“ oder „admin“."),
    "token_exists": ("There is already an API token with this name.", "Ein API-Token mit diesem Namen gibt es schon."),
    "token_not_found": ("API token not found.", "API-Token nicht gefunden."),
    "oidc_url_invalid": ("The address must be a plain https:// address.",
                         "Die Adresse muss eine einfache https://-Adresse sein."),
    "oidc_client_invalid": ("Client ID or secret is missing or invalid.", "Client-ID oder Geheimnis fehlt oder ist ungültig."),
    "oidc_group_missing": ("Please enter the admin group – without it anybody known to the provider could sign in.",
                           "Bitte die Admin-Gruppe eintragen – ohne sie dürfte jeder hinein, den der Anbieter kennt."),
    "oidc_claim_invalid": ("The name of a claim is invalid.", "Der Name eines Claims ist ungültig."),
    "oidc_scope_invalid": ("The scopes are invalid.", "Die Scopes sind ungültig."),
    "oidc_cert": ("The certificate of the sign-in service is not trusted. Store its certificate authority, or check the name.",
                  "Dem Zertifikat des Anmeldedienstes wird nicht vertraut. Dessen Zertifizierungsstelle hinterlegen oder den Namen prüfen."),
    "oidc_unreachable": ("The sign-in service {host} is not reachable.", "Der Anmeldedienst {host} ist nicht erreichbar."),
    "oidc_answer": ("The sign-in service {host} gave an unexpected answer (details in the log).",
                    "Der Anmeldedienst {host} hat unerwartet geantwortet (Einzelheiten im Protokoll)."),
    "oidc_issuer": ("The service calls itself {issuer} – please enter exactly this address.",
                    "Der Dienst nennt sich {issuer} – bitte genau diese Adresse eintragen."),
    "oidc_token": ("The answer of the sign-in service could not be accepted (details in the log).",
                   "Die Antwort des Anmeldedienstes war nicht annehmbar (Einzelheiten im Protokoll)."),
    "oidc_state": ("The sign-in took too long or was started elsewhere. Please try again.",
                   "Die Anmeldung hat zu lange gedauert oder wurde woanders begonnen. Bitte noch einmal versuchen."),
    "oidc_denied": ("The sign-in was cancelled.", "Die Anmeldung wurde abgebrochen."),
    "oidc_not_member": ("Signed in, but not in the group that may administer Spool Center.",
                        "Angemeldet, aber nicht in der Gruppe, die Spool Center verwalten darf."),
    "input_invalid": ("Invalid input: {fields}", "Eingabe ungültig: {fields}"),
}


class AppError(Exception):
    """An error with a translatable message."""

    status = 400

    def __init__(self, key: str, status: int | None = None, raw: str | None = None, **params: Any):
        self.key = key
        self.params = params
        self.raw = raw  # untranslated text, e.g. output of a CUPS tool
        if status is not None:
            self.status = status
        super().__init__(raw or tr(key, "en", **params))

    def text(self, lang: str) -> str:
        return self.raw if self.raw else tr(self.key, lang, **self.params)


def tr(key: str, lang: str, **params: Any) -> str:
    en, de = MESSAGES.get(key, (key, key))
    text = de if lang == "de" else en
    try:
        return text.format(**params)
    except (KeyError, IndexError, ValueError):
        return text


def pick_lang(header_lang: str | None, accept_language: str | None) -> str:
    """X-Lang header from the UI wins, then the browser's Accept-Language."""
    if header_lang in LANGS:
        return header_lang
    for part in (accept_language or "").split(","):
        code = part.split(";")[0].strip().lower()[:2]
        if code in LANGS:
            return code
    return "en"
