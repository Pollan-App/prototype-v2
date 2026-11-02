-- CS492: every regular user
INSERT INTO groups (group_name, email)
SELECT 'CS492', email FROM users WHERE role = 'user';

-- CS101: small group, to test non-member rejection (the other users are outsiders for it)
INSERT INTO groups (group_name, email) VALUES
('CS101', '0@gmail.com'),
('CS101', '1@gmail.com'),
('CS101', '2@gmail.com'),
('CS101', '3@gmail.com'),
('CS101', '4@gmail.com');
