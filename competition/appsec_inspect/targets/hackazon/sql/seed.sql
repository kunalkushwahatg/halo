-- Minimal, schema-correct seed for this image's db.sql.
-- The bundled demo_database.sql targets a newer schema (e.g. tbl_users INSERT has 19
-- values for 14 columns), so users/roles are seeded here instead.
-- assets/config/auth.php sets no hash_method, and PHPixie\Auth\Login\Password defaults it
-- to 'md5', comparing hash('md5', password.salt) against "<hash>:<salt>" stored in the row.
--   test_user / Test!123   (role: user, REST token 'testtoken123')
--   admin     / Admin!123  (roles: user + admin, REST token 'admintoken456')
REPLACE INTO `tbl_roles` (`id`, `name`, `removable`) VALUES (1, 'user', 0), (2, 'admin', 0);

REPLACE INTO `tbl_users`
 (`id`,`username`,`password`,`first_name`,`last_name`,`user_phone`,`email`,`created_on`,`last_login`,`active`,`rest_token`)
VALUES
 (1,'test_user','35f59a45220ea776c862749c3253f7f6:hackazonstatic','Test','User','+1(999) 123-1231','test_user@example.com','2014-07-31 12:14:27','2014-07-31 15:43:01',1,'testtoken123'),
 (2,'admin','4e757d6dcaf7850eee5196207ff4bc08:hackazonstatic','Site','Admin','','admin@hackazon.com','2014-08-28 15:26:33','2014-08-28 15:26:33',1,'admintoken456');

REPLACE INTO `tbl_users_roles` (`id`,`user_id`,`role_id`) VALUES (1,1,1),(2,2,1),(3,2,2);

REPLACE INTO `tbl_wish_list` (`id`,`user_id`,`name`,`type`,`default`,`created_on`) VALUES
 (1,1,'Test Wishlist 1','public',1,'2014-09-16 20:22:25'),
 (2,1,'Test Wishlist 2','public',0,'2014-09-16 20:22:25');
