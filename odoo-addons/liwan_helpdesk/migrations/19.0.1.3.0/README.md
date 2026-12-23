# 19.0.1.3.0

The Support Desk intake adds two tables (`liwan_helpdesk_intake`, `liwan_helpdesk_request_type`) and six optional
columns on `helpdesk_ticket` (`liwan_request_type`, `liwan_requester_name`, `liwan_requester_email`,
`liwan_requester_login`, `liwan_request_page`, `liwan_request_application`). The ORM creates them on upgrade with no
default and no existing row to carry forward (a company with no request type row answers the declared defaults), so no
migration code is needed.
