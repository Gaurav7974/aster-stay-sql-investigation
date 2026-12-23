-- Runs once when the MySQL data volume is first created.
-- The application user needs access to the isolated pytest database too.
CREATE DATABASE IF NOT EXISTS hotel_lab_test
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_0900_ai_ci;

GRANT ALL PRIVILEGES ON hotel_lab_test.* TO 'hotel_app'@'%';
FLUSH PRIVILEGES;
