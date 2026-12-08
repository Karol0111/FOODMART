import datetime
from decimal import Decimal
from django.contrib.admin.sites import site as django_admin_site
from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.test import TestCase, Client, RequestFactory
from django.urls import reverse, NoReverseMatch
from django.utils import timezone
from .forms import FoodItemForm
from .models import (
    Category, FoodItem, RestaurantTable, TableReservation, Order, OrderItem,
    CustomerProfile, Payment, DeliveryPartner,
)


class FoodMartTests(TestCase):
    def setUp(self):
        self.client = Client()
        
        # Create users
        self.customer = User.objects.create_user(username='testcust', password='password123', email='cust@test.com', first_name='Test', last_name='User')
        CustomerProfile.objects.create(user=self.customer, phone='9876543210', address='123 Test St', city='Testville')

        self.admin = User.objects.create_superuser(username='testadmin', password='password123', email='admin@test.com')

        # Create category and food item
        self.category = Category.objects.create(name='Pizzas', slug='pizzas', icon='fa-pizza-slice', description='Delicious Pizzas')
        self.food = FoodItem.objects.create(
            category=self.category,
            name='Test Pizza',
            description='Cheesy test pizza',
            price=Decimal('299.00'),
            is_veg=True,
            is_available=True,
        )

        # Create table
        self.table = RestaurantTable.objects.create(table_number='T-10', capacity=4, location='Main Dining Hall')

    def test_homepage(self):
        response = self.client.get(reverse('home'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'FoodMart')
        self.assertContains(response, 'Test Pizza')

    def test_menu_page_and_filtering(self):
        response = self.client.get(reverse('menu') + '?category=pizzas')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Test Pizza')

    def test_cart_workflow(self):
        # Add to cart
        response = self.client.post(reverse('add_to_cart', args=[self.food.id]), {'quantity': 2}, follow=True)
        self.assertEqual(response.status_code, 200)
        session = self.client.session
        self.assertIn(str(self.food.id), session['cart'])
        self.assertEqual(session['cart'][str(self.food.id)]['quantity'], 2)

        # View cart
        response = self.client.get(reverse('cart'))
        self.assertContains(response, 'Test Pizza')
        self.assertContains(response, '598.00')

    def test_checkout_and_order_tracking(self):
        self.client.login(username='testcust', password='password123')
        # Add to cart first
        self.client.post(reverse('add_to_cart', args=[self.food.id]), {'quantity': 1})
        
        # Post checkout form
        checkout_data = {
            'customer_name': 'Test User',
            'customer_email': 'cust@test.com',
            'customer_phone': '9876543210',
            'delivery_address': '123 Test St',
            'delivery_city': 'Testville',
            'delivery_notes': 'Gate code 1234',
            'payment_method': 'COD',
        }
        response = self.client.post(reverse('checkout'), checkout_data, follow=True)
        self.assertEqual(response.status_code, 200)
        
        order = Order.objects.filter(user=self.customer).first()
        self.assertIsNotNone(order)
        self.assertEqual(order.items.count(), 1)
        self.assertEqual(order.items.first().food_name, 'Test Pizza')
        self.assertContains(response, order.order_number)

        # Totals are derived from the items; payment info comes from the Payment row
        self.assertEqual(order.total_amount, Decimal('299.00'))
        self.assertEqual(order.grand_total, Decimal('329.00'))
        self.assertEqual(order.payment_method, 'COD')
        self.assertEqual(order.payment_status, 'PENDING')

        # Verify Payment record creation
        self.assertTrue(order.payments.exists())
        payment = order.payments.first()
        self.assertEqual(payment.amount, order.grand_total)
        self.assertEqual(payment.payment_method, 'COD')
        self.assertTrue(payment.transaction_id.startswith('PAY-'))

        # Test single-page invoice view
        invoice_response = self.client.get(reverse('order_invoice', args=[order.order_number]))
        self.assertEqual(invoice_response.status_code, 200)
        self.assertContains(invoice_response, 'FoodMart')
        self.assertContains(invoice_response, 'TAX INVOICE')
        self.assertContains(invoice_response, payment.transaction_id)
        self.assertContains(invoice_response, 'Test Pizza')

        # Test restructured single-page kitchen slip (KOT) view
        kot_response = self.client.get(reverse('order_kitchen_slip', args=[order.order_number]))
        self.assertEqual(kot_response.status_code, 200)
        self.assertContains(kot_response, 'Kitchen Order Ticket')
        self.assertContains(kot_response, 'KOT')
        self.assertContains(kot_response, 'Test Pizza')
        self.assertContains(kot_response, order.order_number)

    def test_table_reservation(self):
        self.client.login(username='testcust', password='password123')
        tomorrow = (datetime.date.today() + datetime.timedelta(days=1)).strftime('%Y-%m-%d')
        res_data = {
            'customer_name': 'Test User',
            'customer_email': 'cust@test.com',
            'customer_phone': '9876543210',
            'table': self.table.id,
            'reservation_date': tomorrow,
            'reservation_time': '19:00',
            'guest_count': 2,
            'special_requests': 'Anniversary decoration',
        }
        response = self.client.post(reverse('table_reservation'), res_data, follow=True)
        self.assertEqual(response.status_code, 200)
        
        res = TableReservation.objects.filter(user=self.customer).first()
        self.assertIsNotNone(res)
        self.assertEqual(res.status, 'PENDING')
        self.assertEqual(res.guest_count, 2)

    def test_admin_portal_access_and_order_update(self):
        # Non-staff user cannot access admin portal
        self.client.login(username='testcust', password='password123')
        response = self.client.get(reverse('admin_dashboard'))
        self.assertEqual(response.status_code, 302)

        # Admin user can access
        self.client.login(username='testadmin', password='password123')
        response = self.client.get(reverse('admin_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Restaurant Overview')

    def test_registration_valid(self):
        reg_data = {
            'username': 'newuser1',
            'first_name': 'New',
            'last_name': 'User',
            'email': 'newuser@foodmart.com',
            'phone': '9876543210',
            'password': 'StrongPass123!',
            'confirm_password': 'StrongPass123!',
        }
        response = self.client.post(reverse('register'), reg_data, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(User.objects.filter(username='newuser1').exists())
        user = User.objects.get(username='newuser1')
        self.assertEqual(user.email, 'newuser@foodmart.com')

    def test_registration_invalid_email_format(self):
        reg_data = {
            'username': 'bademailuser',
            'first_name': 'Bad',
            'last_name': 'Email',
            'email': 'not-an-email@nodomain',
            'phone': '9876543210',
            'password': 'StrongPass123!',
            'confirm_password': 'StrongPass123!',
        }
        response = self.client.post(reverse('register'), reg_data)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username='bademailuser').exists())
        self.assertTrue(response.context['form'].has_error('email'))

    def test_registration_duplicate_email(self):
        reg_data = {
            'username': 'dupemailuser',
            'first_name': 'Dup',
            'last_name': 'User',
            'email': 'CUST@TEST.COM',  # Case-insensitive duplicate of cust@test.com
            'phone': '9876543210',
            'password': 'StrongPass123!',
            'confirm_password': 'StrongPass123!',
        }
        response = self.client.post(reverse('register'), reg_data)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username='dupemailuser').exists())
        self.assertTrue(response.context['form'].has_error('email'))
        self.assertIn('An account with this email address is already registered.', response.context['form'].errors['email'])

    def test_registration_weak_passwords(self):
        weak_passwords = [
            'short1!',          # Too short (< 8 chars)
            'nouppercase123!',  # Missing uppercase
            'NOLOWERCASE123!',  # Missing lowercase
            'NoNumberHere!',    # Missing number
            'NoSpecialChar123', # Missing special char
        ]
        for weak_pwd in weak_passwords:
            reg_data = {
                'username': f'user_{weak_pwd[:5]}',
                'first_name': 'Test',
                'last_name': 'User',
                'email': f'{weak_pwd[:5]}@test.com',
                'phone': '9876543210',
                'password': weak_pwd,
                'confirm_password': weak_pwd,
            }
            response = self.client.post(reverse('register'), reg_data)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.context['form'].has_error('password'))

    def test_registration_password_mismatch(self):
        reg_data = {
            'username': 'mismatchuser',
            'first_name': 'Test',
            'last_name': 'User',
            'email': 'mismatch@test.com',
            'phone': '9876543210',
            'password': 'StrongPass123!',
            'confirm_password': 'DifferentPass123!',
        }
        response = self.client.post(reverse('register'), reg_data)
        self.assertEqual(response.status_code, 200)
        self.assertFormError(response.context['form'], 'confirm_password', 'Passwords do not match. Please re-enter your confirm password.')

    def test_registration_invalid_phones(self):
        invalid_phones = [
            '12345',               # Too short (< 10 digits)
            '98765abcde',          # Contains letters
            '0000000000',          # All identical digits
            '1111111111',          # All identical digits
            '0987654321',          # 10-digit starting with 0
            '1234567890123456',    # Exceeds 15 digits
        ]
        for bad_phone in invalid_phones:
            reg_data = {
                'username': f'phone_{bad_phone[:4]}',
                'first_name': 'Test',
                'last_name': 'User',
                'email': f'phone_{bad_phone[:4]}@test.com',
                'phone': bad_phone,
                'password': 'StrongPass123!',
                'confirm_password': 'StrongPass123!',
            }
            response = self.client.post(reverse('register'), reg_data)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.context['form'].has_error('phone'))

    def test_registration_valid_international_phones(self):
        valid_phones = [
            '+91 98765 43210',
            '+1 (555) 234-5678',
            '9876543210',
        ]
        for idx, good_phone in enumerate(valid_phones):
            self.client.logout()
            reg_data = {
                'username': f'validphone_{idx}',
                'first_name': 'Test',
                'last_name': 'User',
                'email': f'validphone_{idx}@test.com',
                'phone': good_phone,
                'password': 'StrongPass123!',
                'confirm_password': 'StrongPass123!',
            }
            response = self.client.post(reverse('register'), reg_data, follow=True)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(User.objects.filter(username=f'validphone_{idx}').exists())

    def test_login_page_no_demo_credentials(self):
        # Ensure login page is accessible and does not expose demo credentials
        response = self.client.get(reverse('login'))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Quick Demo Credentials')
        self.assertNotContains(response, 'customer123')
        self.assertNotContains(response, 'admin123')
        self.assertContains(response, 'Enter your username')

        # Successful login test
        login_res = self.client.post(reverse('login'), {'username': 'testcust', 'password': 'password123'}, follow=True)
        self.assertEqual(login_res.status_code, 200)
        self.assertTrue(login_res.context['user'].is_authenticated)
        self.assertEqual(login_res.context['user'].username, 'testcust')

    def test_admin_food_no_permanent_delete_and_toggle_availability_ajax(self):
        # Permanent delete route must not exist in FoodMart Admin Portal
        with self.assertRaises(NoReverseMatch):
            reverse('admin_food_delete', args=[self.food.id])

        # Django Admin FoodItemAdmin must also disallow permanent delete
        food_admin = django_admin_site._registry[FoodItem]
        req = RequestFactory().get('/admin/')
        req.user = self.admin
        self.assertFalse(food_admin.has_delete_permission(req, self.food))
        self.assertNotIn('delete_selected', food_admin.get_actions(req))

        self.client.login(username='testadmin', password='password123')
        dish = FoodItem.objects.create(
            category=self.category,
            name='Seasonal Pizza',
            description='Limited edition pizza',
            price=Decimal('350.00'),
            is_available=True,
        )

        # Admin food list shows toggle, not permanent delete
        list_res = self.client.get(reverse('admin_food_list'))
        self.assertEqual(list_res.status_code, 200)
        self.assertContains(list_res, 'Mark Out of Stock')
        self.assertNotContains(list_res, 'triggerDeleteDish')

        # Toggle Available -> Out of Stock via AJAX
        res_off = self.client.post(
            reverse('admin_food_toggle_availability', args=[dish.id]),
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(res_off.status_code, 200)
        data_off = res_off.json()
        self.assertTrue(data_off['success'])
        self.assertFalse(data_off['is_available'])
        self.assertEqual(data_off['status_label'], 'Out of Stock')
        dish.refresh_from_db()
        self.assertFalse(dish.is_available)
        self.assertTrue(FoodItem.objects.filter(id=dish.id).exists())

        # Toggle Unavailable -> Available via standard POST
        res_on = self.client.post(reverse('admin_food_toggle_availability', args=[dish.id]), follow=True)
        self.assertEqual(res_on.status_code, 200)
        dish.refresh_from_db()
        self.assertTrue(dish.is_available)

    def test_non_admin_cannot_toggle_food_availability(self):
        self.client.login(username='testcust', password='password123')
        res = self.client.post(reverse('admin_food_toggle_availability', args=[self.food.id]))
        self.assertEqual(res.status_code, 302)
        self.food.refresh_from_db()
        self.assertTrue(self.food.is_available)

    def test_unavailable_food_hidden_from_catalogue_and_restored_when_available(self):
        # Initially visible on home, menu, and detail page
        self.assertContains(self.client.get(reverse('home')), 'Test Pizza')
        self.assertContains(self.client.get(reverse('menu')), 'Test Pizza')
        self.assertEqual(self.client.get(reverse('food_detail', args=[self.food.id])).status_code, 200)

        # Mark unavailable
        self.food.is_available = False
        self.food.save()

        self.assertNotContains(self.client.get(reverse('home')), 'Test Pizza')
        self.assertNotContains(self.client.get(reverse('menu')), 'Test Pizza')
        self.assertEqual(self.client.get(reverse('food_detail', args=[self.food.id])).status_code, 404)

        # Mark available again -> reappears with all details preserved
        self.food.is_available = True
        self.food.save()

        self.assertContains(self.client.get(reverse('home')), 'Test Pizza')
        self.assertContains(self.client.get(reverse('menu')), 'Test Pizza')
        detail_res = self.client.get(reverse('food_detail', args=[self.food.id]))
        self.assertEqual(detail_res.status_code, 200)
        self.assertContains(detail_res, 'Cheesy test pizza')

    def test_unavailable_food_cannot_be_added_to_cart(self):
        self.food.is_available = False
        self.food.save()

        # Standard POST
        res = self.client.post(reverse('add_to_cart', args=[self.food.id]), {'quantity': 2}, follow=True)
        self.assertEqual(res.status_code, 200)
        self.assertNotIn(str(self.food.id), self.client.session.get('cart', {}))

        # AJAX POST
        ajax_res = self.client.post(
            reverse('add_to_cart', args=[self.food.id]),
            {'quantity': 1},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(ajax_res.status_code, 400)
        self.assertFalse(ajax_res.json()['success'])
        self.assertNotIn(str(self.food.id), self.client.session.get('cart', {}))

    def test_cart_update_and_checkout_validate_availability(self):
        self.client.login(username='testcust', password='password123')
        second_food = FoodItem.objects.create(
            category=self.category,
            name='Available Pasta',
            description='Creamy pasta',
            price=Decimal('220.00'),
            is_available=True,
        )

        # Add both while available
        self.client.post(reverse('add_to_cart', args=[self.food.id]), {'quantity': 1})
        self.client.post(reverse('add_to_cart', args=[second_food.id]), {'quantity': 1})

        # Admin marks Test Pizza unavailable after it was added to cart
        self.food.is_available = False
        self.food.save()

        # Updating cart quantity for unavailable item removes it instead of incrementing
        update_res = self.client.post(
            reverse('update_cart', args=[self.food.id]),
            {'action': 'increase'},
            follow=True,
        )
        self.assertEqual(update_res.status_code, 200)
        cart = self.client.session.get('cart', {})
        self.assertNotIn(str(self.food.id), cart)
        self.assertIn(str(second_food.id), cart)

        # Simulate stale session cart containing an unavailable item at checkout time
        session = self.client.session
        session['cart'][str(self.food.id)] = {
            'name': self.food.name,
            'price': str(self.food.price),
            'image_url': self.food.image_url,
            'is_veg': self.food.is_veg,
            'quantity': 1,
        }
        session.save()

        checkout_data = {
            'customer_name': 'Test User',
            'customer_email': 'cust@test.com',
            'customer_phone': '9876543210',
            'delivery_address': '123 Test St',
            'delivery_city': 'Testville',
            'delivery_notes': '',
            'payment_method': 'COD',
        }
        checkout_res = self.client.post(reverse('checkout'), checkout_data)
        self.assertEqual(checkout_res.status_code, 302)
        self.assertEqual(checkout_res.url, reverse('cart'))
        # Order must NOT be created with unavailable food item
        self.assertEqual(Order.objects.count(), 0)
        self.assertNotIn(str(self.food.id), self.client.session.get('cart', {}))

    def test_toggling_availability_preserves_orders_invoices_and_reports(self):
        self.client.login(username='testcust', password='password123')
        self.client.post(reverse('add_to_cart', args=[self.food.id]), {'quantity': 2})
        self.client.post(reverse('checkout'), {
            'customer_name': 'Test User',
            'customer_email': 'cust@test.com',
            'customer_phone': '9876543210',
            'delivery_address': '123 Test St',
            'delivery_city': 'Testville',
            'delivery_notes': '',
            'payment_method': 'UPI',
        })
        order = Order.objects.get(user=self.customer)
        order.order_status = 'DELIVERED'
        order.save()

        # Admin marks Test Pizza unavailable
        self.client.login(username='testadmin', password='password123')
        self.client.post(reverse('admin_food_toggle_availability', args=[self.food.id]))
        self.food.refresh_from_db()
        self.assertFalse(self.food.is_available)

        # Food record and all details remain intact in DB
        self.assertTrue(FoodItem.objects.filter(pk=self.food.pk).exists())
        self.assertEqual(self.food.description, 'Cheesy test pizza')

        # Previous order, invoice, kitchen slip, and reports remain completely intact
        order.refresh_from_db()
        self.assertEqual(order.total_amount, Decimal('598.00'))
        self.assertEqual(order.items.first().food_item_id, self.food.pk)

        invoice_res = self.client.get(reverse('order_invoice', args=[order.order_number]))
        self.assertEqual(invoice_res.status_code, 200)
        self.assertContains(invoice_res, 'Test Pizza')
        self.assertContains(invoice_res, '598.00')

        reports_res = self.client.get(reverse('admin_reports'))
        self.assertEqual(reports_res.status_code, 200)
        self.assertEqual(reports_res.context['total_sales'], Decimal('598.00'))
        self.assertEqual(list(reports_res.context['top_dishes'])[0]['food_name'], 'Test Pizza')
        self.assertEqual(list(reports_res.context['category_sales'])[0]['food_item__category__name'], 'Pizzas')

        # Customer order history & detail still show the past order
        self.client.login(username='testcust', password='password123')
        hist_res = self.client.get(reverse('order_history'))
        self.assertContains(hist_res, order.order_number)
        self.assertContains(hist_res, 'Test Pizza')
        detail_res = self.client.get(reverse('order_detail', args=[order.order_number]))
        self.assertContains(detail_res, 'Test Pizza')

    # ==================================================================
    # Tests for the normalized (3NF) schema
    # ==================================================================
    def _make_order(self, status='DELIVERED', lines=((299, 2),), user=None, rider=None, fee='30.00'):
        order = Order.objects.create(
            user=user, customer_name='Order Person', customer_email='o@test.com',
            customer_phone='9876543210', delivery_address='1 Test Road', delivery_city='Testville',
            delivery_fee=Decimal(fee), order_status=status, delivery_partner=rider,
        )
        for price, qty in lines:
            OrderItem.objects.create(
                order=order, food_item=self.food, food_name='Test Pizza',
                food_price=Decimal(str(price)), quantity=qty,
            )
        return order

    def _reservation_data(self, **overrides):
        data = {
            'customer_name': 'Test User', 'customer_email': 'cust@test.com',
            'customer_phone': '9876543210', 'table': self.table.id,
            'reservation_date': (timezone.localdate() + datetime.timedelta(days=1)).strftime('%Y-%m-%d'),
            'reservation_time': '19:00', 'guest_count': 2, 'special_requests': '',
        }
        data.update(overrides)
        return data

    def test_order_and_item_totals_are_derived(self):
        order = self._make_order(lines=((299, 2), (150, 1)))
        self.assertEqual(sorted(i.subtotal for i in order.items.all()), [Decimal('150.00'), Decimal('598.00')])
        self.assertEqual(order.total_amount, Decimal('748.00'))
        self.assertEqual(order.grand_total, Decimal('778.00'))
        annotated = Order.objects.with_totals().get(pk=order.pk)
        self.assertEqual(annotated.items_total_db, Decimal('748.00'))
        self.assertEqual(annotated.grand_total_db, Decimal('778.00'))

    def test_order_without_items_has_zero_total(self):
        order = self._make_order(lines=())
        self.assertEqual(order.total_amount, Decimal('0.00'))
        self.assertEqual(Order.objects.with_totals().get(pk=order.pk).items_total_db, Decimal('0.00'))

    def test_payment_info_comes_from_payment_table(self):
        order = self._make_order()
        self.assertIsNone(order.payment_method)
        self.assertEqual(order.payment_status, 'PENDING')
        Payment.objects.create(order=order, payment_method='UPI', amount=order.grand_total, status='SUCCESS')
        order = Order.objects.get(pk=order.pk)
        self.assertEqual(order.payment_method, 'UPI')
        self.assertEqual(order.payment_status, 'SUCCESS')
        self.assertTrue(order.is_paid)

    def test_rider_details_live_in_one_delivery_partner_row(self):
        rider = DeliveryPartner.objects.create(name='Ravi', phone='+91 98123 45670')
        first = self._make_order(rider=rider)
        second = self._make_order(rider=rider)
        self.assertEqual(DeliveryPartner.objects.count(), 1)
        self.assertEqual(first.delivery_person_name, 'Ravi')
        self.assertEqual(second.delivery_person_phone, '+91 98123 45670')
        self.assertEqual(rider.orders.count(), 2)

    def test_unassigned_order_has_blank_rider_details(self):
        order = self._make_order()
        self.assertEqual(order.delivery_person_name, '')
        self.assertEqual(order.delivery_person_phone, '')

    def test_checkout_card_marks_payment_success(self):
        self.client.login(username='testcust', password='password123')
        self.client.post(reverse('add_to_cart', args=[self.food.id]), {'quantity': 1})
        self.client.post(reverse('checkout'), {
            'customer_name': 'Test User', 'customer_email': 'cust@test.com',
            'customer_phone': '9876543210', 'delivery_address': '123 Test St',
            'delivery_city': 'Testville', 'delivery_notes': '', 'payment_method': 'CARD',
        })
        order = Order.objects.get(user=self.customer)
        self.assertEqual(order.payment_status, 'SUCCESS')
        self.assertIsNotNone(order.payments.first().paid_at)

    def test_admin_dispatch_updates_rider_and_payment(self):
        self.client.login(username='testadmin', password='password123')
        order = self._make_order(status='OUT_FOR_DELIVERY')
        Payment.objects.create(order=order, payment_method='COD', amount=order.grand_total, status='PENDING')
        data = {
            'order_status': 'DELIVERED', 'payment_status': 'SUCCESS',
            'delivery_person_name': 'Ravi Kumar', 'delivery_person_phone': '9812345670',
            'estimated_delivery_time': 'Delivered in 25 mins',
        }
        response = self.client.post(reverse('admin_order_detail', args=[order.pk]), data)
        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'DELIVERED')
        self.assertEqual(order.delivery_partner.name, 'Ravi Kumar')
        payment = order.payments.first()
        self.assertEqual(payment.status, 'SUCCESS')
        self.assertIsNotNone(payment.paid_at)

        # Dispatching a second order with the same rider reuses the same DeliveryPartner row
        other = self._make_order(status='PREPARING')
        data.update({'order_status': 'OUT_FOR_DELIVERY', 'payment_status': 'PENDING'})
        self.client.post(reverse('admin_order_detail', args=[other.pk]), data)
        other.refresh_from_db()
        self.assertEqual(other.delivery_partner_id, order.delivery_partner_id)
        self.assertEqual(DeliveryPartner.objects.count(), 1)

    def test_admin_rider_needs_name_and_phone_together(self):
        self.client.login(username='testadmin', password='password123')
        order = self._make_order(status='PREPARING')
        response = self.client.post(reverse('admin_order_detail', args=[order.pk]), {
            'order_status': 'OUT_FOR_DELIVERY', 'payment_status': 'PENDING',
            'delivery_person_name': 'No Phone', 'delivery_person_phone': '',
            'estimated_delivery_time': '10 mins',
        })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['form'].has_error('delivery_person_phone'))
        order.refresh_from_db()
        self.assertIsNone(order.delivery_partner)

    def test_food_form_stores_typed_prep_time_and_calories(self):
        form = FoodItemForm({
            'name': 'Form Dish', 'category': self.category.id, 'price': '120.00',
            'description': 'Tasty', 'image_url': '', 'is_veg': 'on', 'is_available': 'on',
            'preparation_time': '15-20 mins', 'calories': '320 kcal',
        })
        self.assertTrue(form.is_valid(), form.errors)
        item = form.save()
        self.assertEqual((item.prep_time_min, item.prep_time_max, item.calories_kcal), (15, 20, 320))
        self.assertEqual(item.preparation_time, '15-20 mins')
        self.assertEqual(item.calories, '320 kcal')

    def test_food_form_rejects_bad_prep_time(self):
        base = {'name': 'Bad Dish', 'category': self.category.id, 'price': '10.00', 'description': 'x'}
        for bad in ('soon', '25-20 mins', '9999 mins'):
            form = FoodItemForm({**base, 'preparation_time': bad, 'calories': ''})
            self.assertFalse(form.is_valid(), bad)
            self.assertIn('preparation_time', form.errors)

    def test_reservation_double_booking_is_blocked(self):
        self.client.login(username='testcust', password='password123')
        self.client.post(reverse('table_reservation'), self._reservation_data())
        response = self.client.post(reverse('table_reservation'), self._reservation_data())
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['form'].non_field_errors())
        self.assertEqual(TableReservation.objects.filter(table=self.table).count(), 1)

    def test_cancelled_booking_frees_the_slot(self):
        self.client.login(username='testcust', password='password123')
        data = self._reservation_data()
        TableReservation.objects.create(
            customer_name='Earlier', customer_email='e@test.com', customer_phone='9876543210',
            table=self.table, reservation_date=data['reservation_date'],
            reservation_time=data['reservation_time'], guest_count=2, status='CANCELLED',
        )
        self.client.post(reverse('table_reservation'), data)
        active = TableReservation.objects.filter(table=self.table).exclude(status='CANCELLED')
        self.assertEqual(active.count(), 1)

    def test_reservation_guest_count_cannot_exceed_table_capacity(self):
        self.client.login(username='testcust', password='password123')
        # Exceeding selected table capacity (4) is rejected on guest_count
        response = self.client.post(reverse('table_reservation'), self._reservation_data(guest_count=6))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['form'].has_error('guest_count'))
        self.assertEqual(TableReservation.objects.count(), 0)

        # Exceeding largest active table capacity even with no table selected is rejected
        response_auto = self.client.post(
            reverse('table_reservation'),
            self._reservation_data(table='', guest_count=6),
        )
        self.assertEqual(response_auto.status_code, 200)
        self.assertTrue(response_auto.context['form'].has_error('guest_count'))
        self.assertEqual(TableReservation.objects.count(), 0)

        # Page exposes table capacity metadata and max guest attribute
        get_res = self.client.get(reverse('table_reservation'))
        self.assertEqual(get_res.context['form'].fields['guest_count'].widget.attrs['max'], 4)
        self.assertEqual(get_res.context['tables_meta'][0]['capacity'], 4)

    def test_database_blocks_duplicate_active_slot_and_zero_quantity(self):
        slot = dict(
            customer_name='A', customer_email='a@test.com', customer_phone='9876543210',
            table=self.table, reservation_date=timezone.localdate(),
            reservation_time=datetime.time(20, 0), guest_count=2,
        )
        TableReservation.objects.create(status='PENDING', **slot)
        with self.assertRaises(IntegrityError), transaction.atomic():
            TableReservation.objects.create(status='CONFIRMED', **slot)

        order = self._make_order(lines=())
        with self.assertRaises(IntegrityError), transaction.atomic():
            OrderItem.objects.create(order=order, food_name='Zero', food_price=Decimal('10.00'), quantity=0)

    def test_admin_dashboard_and_reports_use_derived_totals(self):
        self.client.login(username='testadmin', password='password123')
        delivered = self._make_order(status='DELIVERED', lines=((299, 2),))            # 598
        self._make_order(status='CANCELLED', lines=((100, 1),))                        # 100
        pending = self._make_order(status='PENDING', lines=((50, 3),))                 # 150
        Payment.objects.create(order=delivered, payment_method='UPI', amount=delivered.grand_total, status='SUCCESS')
        Payment.objects.create(order=pending, payment_method='COD', amount=pending.grand_total, status='PENDING')

        response = self.client.get(reverse('admin_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total_revenue'], Decimal('598.00'))
        self.assertEqual(response.context['all_revenue'], Decimal('748.00'))   # cancelled excluded

        response = self.client.get(reverse('admin_reports'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total_sales'], Decimal('598.00'))
        top = list(response.context['top_dishes'])
        self.assertEqual(top[0]['food_name'], 'Test Pizza')
        self.assertEqual(top[0]['total_qty'], 6)
        self.assertEqual(top[0]['total_revenue'], Decimal('848.00'))
        methods = {row['payment_method']: row['count'] for row in response.context['payment_breakdown']}
        self.assertEqual(methods, {'UPI': 1, 'COD': 1})

    def test_admin_customer_list_counts_are_not_multiplied(self):
        self.client.login(username='testadmin', password='password123')
        self._make_order(user=self.customer)
        self._make_order(user=self.customer)
        TableReservation.objects.create(
            user=self.customer, customer_name='Test User', customer_email='cust@test.com',
            customer_phone='9876543210', table=self.table,
            reservation_date=timezone.localdate(), reservation_time=datetime.time(18, 0), guest_count=2,
        )
        response = self.client.get(reverse('admin_customer_list'))
        self.assertEqual(response.status_code, 200)
        row = next(c for c in response.context['customers'] if c.pk == self.customer.pk)
        self.assertEqual(row.order_count, 2)
        self.assertEqual(row.reservation_count, 1)

    def test_admin_approved_reservation_shows_table_as_reserved(self):
        # Customer reserves a table -> initially PENDING, so table is not yet marked Reserved
        self.client.login(username='testcust', password='password123')
        self.client.post(reverse('table_reservation'), self._reservation_data())
        res = TableReservation.objects.get(user=self.customer, table=self.table)
        self.assertEqual(res.status, 'PENDING')

        page_before = self.client.get(reverse('table_reservation'))
        self.assertEqual(page_before.status_code, 200)
        status_before = next(ts for ts in page_before.context['table_statuses'] if ts['table'].pk == self.table.pk)
        self.assertFalse(status_before['is_reserved'])
        self.assertEqual(page_before.context['confirmed_reservations_data'], [])

        # Admin approves the reservation -> table is now shown as Reserved
        self.client.login(username='testadmin', password='password123')
        approve_res = self.client.post(
            reverse('admin_reservation_update_status', args=[res.pk, 'CONFIRMED']),
            follow=True,
        )
        self.assertEqual(approve_res.status_code, 200)
        res.refresh_from_db()
        self.assertEqual(res.status, 'CONFIRMED')

        admin_list = self.client.get(reverse('admin_reservation_list'))
        admin_table_status = next(ts for ts in admin_list.context['table_statuses'] if ts['table'].pk == self.table.pk)
        self.assertTrue(admin_table_status['is_reserved'])
        self.assertContains(admin_list, 'Reserved')

        admin_dash = self.client.get(reverse('admin_dashboard'))
        self.assertContains(admin_dash, 'Reserved')

        # Customer views see the table as Reserved
        self.client.login(username='testcust', password='password123')
        page_after = self.client.get(reverse('table_reservation'))
        status_after = next(ts for ts in page_after.context['table_statuses'] if ts['table'].pk == self.table.pk)
        self.assertTrue(status_after['is_reserved'])
        self.assertEqual(len(page_after.context['confirmed_reservations_data']), 1)
        self.assertContains(page_after, 'Reserved')

        history_res = self.client.get(reverse('reservation_history'))
        self.assertContains(history_res, 'Reserved')

        # Once completed, the table becomes Available again
        self.client.login(username='testadmin', password='password123')
        self.client.post(reverse('admin_reservation_update_status', args=[res.pk, 'COMPLETED']))
        page_done = self.client.get(reverse('table_reservation'))
        status_done = next(ts for ts in page_done.context['table_statuses'] if ts['table'].pk == self.table.pk)
        self.assertFalse(status_done['is_reserved'])

    def test_delivery_time_calculated_and_updated_on_delivery(self):
        # 1. Checkout calculates ETA from food prep_time_min/max + transit
        self.food.prep_time_min = 10
        self.food.prep_time_max = 15
        self.food.save()

        self.client.login(username='testcust', password='password123')
        self.client.post(reverse('add_to_cart', args=[self.food.id]), {'quantity': 1})
        self.client.post(reverse('checkout'), {
            'customer_name': 'Test User',
            'customer_email': 'cust@test.com',
            'customer_phone': '9876543210',
            'delivery_address': '123 Test St',
            'delivery_city': 'Testville',
            'delivery_notes': '',
            'payment_method': 'COD',
        })
        order = Order.objects.get(user=self.customer)
        self.assertEqual(order.estimated_delivery_time, '25 - 35 mins')

        # 2. Admin marks OUT_FOR_DELIVERY without editing estimated_delivery_time -> auto-updates
        self.client.login(username='testadmin', password='password123')
        self.client.post(reverse('admin_order_detail', args=[order.pk]), {
            'order_status': 'OUT_FOR_DELIVERY',
            'payment_status': 'PENDING',
            'delivery_person_name': '',
            'delivery_person_phone': '',
            'estimated_delivery_time': order.estimated_delivery_time,
        })
        order.refresh_from_db()
        self.assertEqual(order.estimated_delivery_time, '10 - 20 mins')

        # 3. Admin marks DELIVERED without editing estimated_delivery_time -> auto-updates to actual delivered time
        Order.objects.filter(pk=order.pk).update(created_at=timezone.now() - datetime.timedelta(minutes=22))
        order.refresh_from_db()
        self.client.post(reverse('admin_order_detail', args=[order.pk]), {
            'order_status': 'DELIVERED',
            'payment_status': 'SUCCESS',
            'delivery_person_name': '',
            'delivery_person_phone': '',
            'estimated_delivery_time': order.estimated_delivery_time,
        })
        order.refresh_from_db()
        self.assertEqual(order.estimated_delivery_time, 'Delivered in 22 mins')

        detail_res = self.client.get(reverse('order_detail', args=[order.order_number]))
        self.assertContains(detail_res, 'Delivery Time')
        self.assertContains(detail_res, 'Delivered in 22 mins')
        self.assertNotContains(detail_res, 'On Schedule')

        # 4. Existing already-delivered orders with stale default "30 - 45 mins" also display actual delivered time
        stale = self._make_order(status='CONFIRMED')
        Order.objects.filter(pk=stale.pk).update(
            order_status='DELIVERED',
            estimated_delivery_time='30 - 45 mins',
            created_at=timezone.now() - datetime.timedelta(minutes=18),
            updated_at=timezone.now(),
        )
        stale.refresh_from_db()
        self.assertEqual(stale.delivery_time_display, 'Delivered in 18 mins')

    def test_admin_food_stock_management_and_auto_out_of_stock(self):
        self.client.login(username='testadmin', password='password123')

        # 1. Admin creates a dish with stock_quantity, min and max order quantities
        create_res = self.client.post(reverse('admin_food_add'), {
            'name': 'Chef Thali',
            'category': self.category.id,
            'price': '240.00',
            'description': 'Royal thali',
            'image_url': '',
            'stock_quantity': 4,
            'minimum_order_quantity': 2,
            'maximum_order_quantity': 5,
            'is_veg': 'on',
            'is_available': 'on',
            'preparation_time': '20-25 mins',
            'calories': '650 kcal',
        }, follow=True)
        self.assertEqual(create_res.status_code, 200)
        thali = FoodItem.objects.get(name='Chef Thali')
        self.assertEqual(thali.stock_quantity, 4)
        self.assertEqual(thali.minimum_order_quantity, 2)
        self.assertEqual(thali.maximum_order_quantity, 5)
        self.assertTrue(thali.is_available)

        # Admin food list displays stock quantity and order limits
        list_res = self.client.get(reverse('admin_food_list'))
        self.assertContains(list_res, 'Chef Thali')
        self.assertContains(list_res, 'Order Qty: 2–5')

        # 2. Setting stock_quantity to 0 via admin stock update automatically marks Out of Stock
        zero_res = self.client.post(
            reverse('admin_food_update_stock', args=[thali.pk]),
            {'stock_quantity': 0},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(zero_res.status_code, 200)
        zero_data = zero_res.json()
        self.assertTrue(zero_data['success'])
        self.assertEqual(zero_data['stock_quantity'], 0)
        self.assertFalse(zero_data['is_available'])
        self.assertEqual(zero_data['status_label'], 'Out of Stock')
        thali.refresh_from_db()
        self.assertEqual(thali.stock_quantity, 0)
        self.assertFalse(thali.is_available)

        # Cannot mark Available while stock is 0
        toggle_err = self.client.post(
            reverse('admin_food_toggle_availability', args=[thali.pk]),
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(toggle_err.status_code, 400)
        self.assertFalse(toggle_err.json()['success'])

        # 3. Admin adds stock back and marks Available
        self.client.post(reverse('admin_food_update_stock', args=[thali.pk]), {'stock_quantity': 3})
        self.client.post(reverse('admin_food_toggle_availability', args=[thali.pk]))
        thali.refresh_from_db()
        self.assertEqual(thali.stock_quantity, 3)
        self.assertTrue(thali.is_available)

        # 4. FoodItemForm rejects max < min
        bad_form = FoodItemForm({
            'name': 'Bad Qty', 'category': self.category.id, 'price': '100.00',
            'description': 'x', 'stock_quantity': 10,
            'minimum_order_quantity': 5, 'maximum_order_quantity': 2,
            'preparation_time': '10 mins', 'calories': '',
        })
        self.assertFalse(bad_form.is_valid())
        self.assertIn('maximum_order_quantity', bad_form.errors)

    def test_stock_and_order_quantity_limits_enforced_and_order_history_preserved(self):
        dish = FoodItem.objects.create(
            category=self.category,
            name='Limited Burger',
            description='Special burger',
            price=Decimal('180.00'),
            stock_quantity=3,
            minimum_order_quantity=2,
            maximum_order_quantity=4,
            is_available=True,
        )
        self.client.login(username='testcust', password='password123')

        # Below minimum_order_quantity (1 < 2) is rejected
        low_res = self.client.post(
            reverse('add_to_cart', args=[dish.pk]),
            {'quantity': 1},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(low_res.status_code, 400)
        self.assertNotIn(str(dish.pk), self.client.session.get('cart', {}))

        # Above stock_quantity (4 > 3) is rejected
        high_res = self.client.post(
            reverse('add_to_cart', args=[dish.pk]),
            {'quantity': 4},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(high_res.status_code, 400)

        # Valid qty (3) -> checkout consumes remaining stock and auto-marks Out of Stock
        ok_res = self.client.post(reverse('add_to_cart', args=[dish.pk]), {'quantity': 3})
        self.assertEqual(ok_res.status_code, 302)
        self.client.post(reverse('checkout'), {
            'customer_name': 'Test User',
            'customer_email': 'cust@test.com',
            'customer_phone': '9876543210',
            'delivery_address': '123 Test St',
            'delivery_city': 'Testville',
            'delivery_notes': '',
            'payment_method': 'COD',
        })
        dish.refresh_from_db()
        self.assertEqual(dish.stock_quantity, 0)
        self.assertFalse(dish.is_available)

        # Food item associated with orders cannot be permanently deleted, preserving order history
        with self.assertRaises(ProtectedError):
            dish.delete()
        self.assertTrue(FoodItem.objects.filter(pk=dish.pk).exists())
        order = Order.objects.get(user=self.customer)
        self.assertEqual(order.items.first().food_item_id, dish.pk)
        self.assertContains(self.client.get(reverse('order_history')), 'Limited Burger')