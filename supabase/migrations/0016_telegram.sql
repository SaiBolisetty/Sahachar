-- 0016_telegram.sql
-- The owner's Telegram chat, once they have shared their own number with the bot. Telegram names a
-- person by an account id, not a phone number, so the link is kept here. One chat, one business.

alter table sellers add column telegram_chat_id bigint unique;
alter table sellers add column telegram_linked_at timestamptz;
