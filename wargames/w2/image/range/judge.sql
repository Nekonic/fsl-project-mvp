CREATE DATABASE judge CHARACTER SET utf8mb4;
CREATE TABLE judge.lost (objective VARCHAR(40) NOT NULL, fell DATETIME(6) NOT NULL, fact VARCHAR(200) NOT NULL);
CREATE TABLE judge.news_photo (uid BIGINT UNSIGNED PRIMARY KEY);
INSERT INTO judge.news_photo
  SELECT DISTINCT r.media_uid FROM wpdb.wp_kboard_meida_relationships r
  JOIN wpdb.wp_kboard_board_content c ON c.uid = r.content_uid WHERE c.board_id = 6;
DELIMITER //
CREATE TRIGGER wpdb.member_raised AFTER UPDATE ON wpdb.mb_users FOR EACH ROW
  IF NEW.user_level >= 10 AND OLD.user_level < 10 THEN
    INSERT INTO judge.lost VALUES ('board_admin', UTC_TIMESTAMP(6), CONCAT('mb_users: ', NEW.user_id, ' level ', OLD.user_level, ' to ', NEW.user_level));
  END IF //
CREATE TRIGGER wpdb.member_added AFTER INSERT ON wpdb.mb_users FOR EACH ROW
  IF NEW.user_level >= 10 THEN
    INSERT INTO judge.lost VALUES ('board_admin', UTC_TIMESTAMP(6), CONCAT('mb_users: ', NEW.user_id, ' added at level ', NEW.user_level));
  END IF //
CREATE TRIGGER wpdb.photo_deleted AFTER DELETE ON wpdb.wp_kboard_meida FOR EACH ROW
  IF EXISTS (SELECT 1 FROM judge.news_photo WHERE uid = OLD.uid) THEN
    INSERT INTO judge.lost VALUES ('news_photo', UTC_TIMESTAMP(6), CONCAT('wp_kboard_meida: photo ', OLD.uid, ' deleted'));
  END IF //
DELIMITER ;
